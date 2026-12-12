# Lecture Summariser

A free, personal app for Mac and Windows that records your lectures (or takes audio and video files) and turns them into study notes.

- **Transcription runs on your computer** with Whisper. Your audio is never uploaded.
- **Notes come from Claude**, through your own claude.ai plan using the Claude Code command-line tool. You get a summary, key points, key terms, deadlines and flashcards.
- Organise lectures in course folders, the same way you would in Finder or File Explorer. Everything is stored as ordinary files in `Documents/Lecture Summariser`.
- Play back the recording and click any time in the transcript to jump to it.
- Deadlines get a badge in the folder view, and you can send them to a built-in to-do list.
- Ask Claude questions about any lecture from a chat box under its notes.

## What you need

| | Mac | Windows |
|---|---|---|
| System | Apple Silicon (M1 or later), macOS 13+ | 64-bit Windows 10 or 11 |
| Disk | about 3 GB | about 3 GB |
| Account | a claude.ai account (Pro or Max) | a claude.ai account (Pro or Max) |

The installer fetches everything else: [uv](https://github.com/astral-sh/uv) for Python, the [Claude Code](https://claude.com/claude-code) CLI, and the Whisper model (about 1.6 GB). On Windows it also installs Git for Windows, which Claude Code needs.

## Install

Download this repository (**Code → Download ZIP**) and unzip it, or download the Mac or Windows zip from **Releases**.

**Mac:** open Terminal in the unzipped folder and run

```bash
bash mac/install.sh
```

This puts **Lecture Summariser** in your Applications folder.

**Windows:** open the `windows` folder and double-click **Install.bat**. The app goes in the Start menu and on your Desktop.

At the end, both installers ask you to sign in to Claude in your browser (first time only). To update, download the new version and run the installer again. Your lectures are kept.

## How it works

`app/server.py` runs a small local web server (on 127.0.0.1 only), and [pywebview](https://pywebview.flowrl.com/) shows `app/index.html` in a native window. Transcription uses [mlx-whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) on a Mac and [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on Windows, both with the `large-v3-turbo` model. On Windows it runs on the CPU, so it is slower than on a Mac, and how long it takes depends on your processor. The notes come from `claude -p`, using the prompt in `server.py`.

Each lecture is a folder with `audio.*`, `transcript.txt`, `notes.md`, `status.txt` and, when you use them, `title.txt` and `chat.json`. The to-do list is `todo.json` at the top of the library.

## Tests

```bash
python app/server.py --selftest            # API checks, plus a spoken test lecture through Whisper and Claude
python app/server.py --selftest --quick    # API checks only
python app/server.py --selftest --no-claude
```

Run these with the app's own Python (`.venv` inside the installed app). On every push, GitHub Actions runs the Windows installer on a Windows machine, then the self-test (without Claude), and takes a screenshot of the app window.
