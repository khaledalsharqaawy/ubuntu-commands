# Ubuntu Commands

[النسخة العربية](README.md)

**By Khaled Alsharqaawy**

**Tested on:** Ubuntu 26.04 (Python 3.14 and GTK3 3.24.52) with Orca 50.

An Arabic terminal-command reference: a small program that gathers terminal commands into **43 sections** with **766 commands**, each with a short explanation and an example. Written in Python and GTK3, it works with the Orca screen reader, and it looks clear to sighted users too.

Among the commands:

- **392 commands** run from inside the program directly (reading information only; nothing on the machine changes).
- **14 commands take an input:** the program asks you for a file or folder path, checks it, then runs the command and shows the result.
- **360 commands are copy-only:** because they change something important (deleting, installing, system settings, services). These are copied for you to paste into the terminal after you review them yourself.

## Installation

```bash
mkdir -p ~/ubuntu-commands && cd ~/ubuntu-commands && curl -sLO https://github.com/khaledalsharqaawy/ubuntu-commands/releases/latest/download/ubuntu-commands.zip && unzip -q -o ubuntu-commands.zip && bash ubuntu-commands/install.sh
```

## How it works

1. When it opens, focus is on the sections list. Use the up and down arrows to choose a section.
2. Tab moves you to the commands of the section you are on only.
3. Enter runs the command. If the command takes an input, a window asks you for the path. And if the command is copy-only, Enter copies it instead of running it.
4. The result appears in a read-only area, and focus moves to it so Orca reads it.
5. Tab from the result takes you to the "Copy the command" button, then "Copy the result", then the other buttons.
6. Shift+Tab takes you one step back. Esc closes any window without running anything.

## Buttons

| Button | What it does |
| --- | --- |
| "Command information" | Explains what the command does and whether it runs or is copy-only, without running it |
| "Copy the command" | Copies the command itself to the clipboard |
| "Copy the result" | Copies the text of the result shown |
| "Add a command" | Adds a command to the section you are on |
| "Remove one of my commands" | Removes a command you added yourself |
| "Add a section" | Creates a new section of your own and puts in it the commands you use |
| "Remove one of my sections" | Removes a section you created; it first tells you how many commands would be deleted with it, and takes a backup of your data before deleting. From the keyboard: focus starts on the "Remove" button, Space or Enter confirms, and Esc cancels |

## Your own commands

Your commands and sections are saved in:

```
~/.local/share/ubuntu-commands/user-commands.json
```

An update replaces the program only, and your commands and sections stay as they are.

## Safety

- No hidden shell, and no free-typed commands are executed. Free text is saved, read and copied only.
- Commands that change the system (deleting, installing, services, settings) are copied only, and are not run from the program.
- Commands that take an input check the path first, and it may not start with a dash or contain shell characters.

## Removal

```bash
bash install.sh remove
    # removes the program files and its menu entry, and keeps your commands and sections
    # in ~/.local/share/ubuntu-commands/user-commands.json

bash uninstall.sh --purge
    # removes everything, and leaves a copy of your commands in your home folder
```

## Versions and machines

The settings commands read from GNOME 50: font smoothing now comes from `org.gnome.desktop.interface font-antialiasing` instead of `org.gnome.settings-daemon.plugins.xsettings`.

And one command tells you the version numbers on your machine and what is working:

```bash
python3 ~/.local/share/ubuntu-commands/ubuntu_commands.py --stats
```

## License

All rights reserved to its author.
