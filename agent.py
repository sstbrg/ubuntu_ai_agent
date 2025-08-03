#!/usr/bin/env python3
import sys
import os
import subprocess
import json

# --- Environment Verification ---
# This check ensures the script is running inside a Python virtual environment.
if sys.prefix == sys.base_prefix:
    print("\033[1;31m🔴 Error: This script must be run inside a Python virtual environment.\033[0m")
    print("Please activate your virtual environment first (e.g., 'source ~/gemini-agent-env/bin/activate')")
    sys.exit(1)
# --- End Verification ---

try:
    import google.generativeai as genai
except ImportError:
    print(f"\033[1;31m🔴 Error: The 'google-generativeai' module is missing.\033[0m")
    print("Please ensure it is installed in your active environment: 'pip install google-generativeai'")
    sys.exit(1)


# --- Configuration ---
# Fetch API key from environment variable
API_KEY = os.getenv('GEMINI_API_KEY')
if not API_KEY:
    print("🔴 Error: GEMINI_API_KEY environment variable not set.")
    sys.exit(1)

genai.configure(api_key=API_KEY)
model = genai.GenerativeModel('gemini-1.5-flash')
# --- End Configuration ---


def get_command(user_prompt):
    """Asks Gemini to convert a user prompt into a shell command."""
    system_instruction = (
        "You are an expert in Linux shell commands. "
        "Convert the user's request into a single, executable bash command. "
        "Provide only the command as raw text, without any markdown, backticks, or explanation."
    )
    try:
        response = model.generate_content(
            f"{system_instruction}\n\nUser request: '{user_prompt}'"
        )
        command = response.text.strip()
        return command
    except Exception as e:
        print(f"🔴 Error contacting Gemini API: {e}")
        return None

def get_fixed_command(broken_command, error_message):
    """Asks Gemini to fix a broken shell command based on shellcheck feedback."""
    system_instruction = (
        "You are an expert in Linux shell commands. The user's previous command attempt failed validation. "
        "Your task is to fix the shell command based on the provided error message. "
        "Only output the corrected, executable bash command. Do not use markdown, backticks, or any other formatting."
    )
    prompt = (
        f"{system_instruction}\n\n"
        f"Broken command: `{broken_command}`\n\n"
        f"Validation error: {error_message}\n\n"
        "Corrected command:"
    )
    try:
        response = model.generate_content(prompt)
        command = response.text.strip()
        return command
    except Exception as e:
        print(f"🔴 Error contacting Gemini API for a fix: {e}")
        return None


def is_command_safe(command: str) -> (bool, str):
    """
    Checks a command for high-risk security patterns and syntax errors.
    Returns a tuple: (is_safe: bool, message: str)
    """
    # 1. Security Check: Look for high-risk patterns.
    DANGEROUS_PATTERNS = [
        'rm -rf /', 'mkfs', 'dd ', '> /dev/sd',
        '| bash', '| sh', 'curl |', 'wget |',
    ]
    for pattern in DANGEROUS_PATTERNS:
        if pattern in command:
            return (False, f"High-risk security pattern detected: Command contains '{pattern}'.")

    # 2. Validity Check: Call the 'shellcheck' command-line tool directly.
    try:
        process = subprocess.run(
            ['shellcheck', '-', '-f', 'json', '--shell=bash'], # Specify shell to fix SC2148
            input=command,
            capture_output=True,
            text=True,
            check=False
        )
        if process.returncode > 1:
            error_details = process.stderr or f"Shellcheck exited with code {process.returncode}"
            return (False, f"An error occurred during shellcheck validation: {error_details}")

        if process.stdout:
            findings = json.loads(process.stdout)
            if findings:
                error_messages = "\n".join([f"- {f['message']} (Code: SC{f['code']})" for f in findings])
                return (False, f"Shellcheck found potential issues:\n{error_messages}")

    except FileNotFoundError:
        return (False, "Security validation failed: The 'shellcheck' command-line tool is not installed. Please run 'sudo apt install shellcheck'.")
    except Exception as e:
        return (False, f"An unexpected error occurred during shellcheck validation: {e}")

    return (True, "Command passed security and syntax checks.")

def is_destructive(command: str) -> bool:
    """
    Analyzes a command to determine if it's potentially destructive (modifies/deletes files).
    This is a heuristic check for common file-modifying commands.
    """
    # List of commands that primarily modify the filesystem or system state.
    # Using startswith to catch commands like 'sed -i'.
    destructive_commands = [
        'rm', 'mv', 'cp', 'install', 'dd', 'mkfs', 'mkdir', 'touch',
        'chmod', 'chown', 'ln', 'tee', 'sed -i', 'apt', 'dpkg', 'snap'
    ]

    command_lower = command.strip().lower()

    # Check if the command starts with a known destructive command
    for destructive_cmd in destructive_commands:
        if command_lower.startswith(destructive_cmd):
            return True
        
    # Check for redirection operators that write to files.
    # We check for spaces to avoid matching on things like 'echo "a>b"'
    if ' >' in command or ' >>' in command:
        return True
        
    # Any command running with sudo is considered destructive
    if command_lower.startswith('sudo '):
        return True

    return False

def execute_command(command: str):
    """Executes the given command and handles success or failure."""
    try:
        print("🚀 Executing...")
        subprocess.run(command, shell=True, check=True, executable='/bin/bash')
        print("\n✅ Command executed successfully.")
    except subprocess.CalledProcessError as e:
        print(f"🔴 Error executing command: It returned a non-zero exit code {e.returncode}.")
    except Exception as e:
        print(f"An unexpected error occurred during execution: {e}")


def main():
    """Main function to run the agent."""
    if len(sys.argv) < 2:
        print("Usage: python3 agent.py \"your request\"")
        sys.exit(1)

    user_request = " ".join(sys.argv[1:])
    print(f"🤖 Agent received request: \"{user_request}\"")

    command_to_run = get_command(user_request)
    if not command_to_run:
        print("🔴 Agent could not generate an initial command. Aborting.")
        sys.exit(1)

    MAX_RETRIES = 2
    for i in range(MAX_RETRIES + 1):
        print(f"🔬 Attempt {i+1}: Testing command: \"{command_to_run}\"")
        is_safe, message = is_command_safe(command_to_run)

        if is_safe:
            print(f"\033[1;32m✅ {message}\033[0m")
            break  # Command is good, exit the loop

        print(f"\033[1;33m⚠️ Command failed validation.\033[0m")
        print(message)

        if i == MAX_RETRIES:
            print(f"\n\033[1;31m🚫 Agent could not generate a valid command after {MAX_RETRIES + 1} attempts. Aborting.\033[0m")
            sys.exit(1)

        print("Asking for a fix...")
        command_to_run = get_fixed_command(command_to_run, message)
        if not command_to_run:
            print("🔴 Agent could not generate a fix. Aborting.")
            sys.exit(1)

    # --- Execution Logic ---
    if is_destructive(command_to_run):
        print("\n💡 This command may modify files or system state.")
        print(f"    \033[1;33m{command_to_run}\033[0m\n")
        try:
            confirm = input("Do you want to execute this command? [y/N] ")
            if confirm.lower() == 'y':
                execute_command(command_to_run)
            else:
                print("🚫 Execution cancelled.")
        except EOFError:
             print("\n🚫 Execution cancelled (no input received).")
    else:
        print(f"\n✅ This command appears to be read-only. Executing automatically.")
        print(f"    \033[1;32m{command_to_run}\033[0m")
        execute_command(command_to_run)


if __name__ == "__main__":
    main()

