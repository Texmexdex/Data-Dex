"""Guided, local-only setup wizard for a new user.

Walks through privacy, hardware check, model download, naming, and building
the archive from the user's own Facebook/Instagram export. No data leaves
the machine.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from config import DEFAULT_EXPORT_DIR, export_dir, load_config, save_config
import system_check


LINE = "=" * 64


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or default


def yes_no(prompt: str, default_yes=True) -> bool:
    hint = "Y/n" if default_yes else "y/N"
    answer = input(f"{prompt} ({hint}): ").strip().lower()
    if not answer:
        return default_yes
    return answer.startswith("y")


def welcome():
    print(LINE)
    print(" Data-Dex - Local Setup")
    print(" Your Data Index. Taking your data back from the man,")
    print(" to make it work for YOU... man.")
    print(LINE)
    print(
        "\nThis tool builds a private, searchable archive of your own\n"
        "Facebook and Instagram messages and analyzes them with a local AI.\n\n"
        "PRIVACY: Everything runs on THIS computer. Your messages, the\n"
        "database, and the AI all stay local. Nothing is uploaded.\n"
        "Only use this with message exports that belong to you.\n"
    )
    if not yes_no("Continue with setup?"):
        sys.exit(0)


def hardware_and_model(config: dict):
    info = system_check.summary()
    rec = info["recommended"]
    print("\n" + LINE)
    print(" Step 1 of 4 - System check and model recommendation")
    print(LINE)
    print(f"  Python:        {info['python']}")
    print(f"  System RAM:    {info['ram_gb']} GB")
    print(f"  NVIDIA GPU:    {'yes' if info['gpu'] else 'not detected'}")
    print(f"  Free disk:     {info['free_disk_gb']} GB")
    print(f"  Model tool:    {info['provider']}")
    print(f"\n  Recommended local model for your RAM:\n    {rec.label}")
    print(f"    Download size ~{rec.approx_download_gb} GB\n")

    provider = info["provider"]
    if provider == "ollama":
        config["llm_provider"] = "ollama"
        config["llm_base_url"] = "http://127.0.0.1:11434/v1"
        if yes_no(f"Download {rec.ollama_id} now with Ollama?"):
            run_stream(["ollama", "pull", rec.ollama_id])
        print("\n  Start it any time with:  ollama run " + rec.ollama_id)
    elif provider == "lmstudio":
        config["llm_provider"] = "lmstudio"
        config["llm_base_url"] = "http://127.0.0.1:1234/v1"
        if yes_no(f"Download a model with the LM Studio CLI now?"):
            run_stream(["lms", "get", rec.lmstudio_hint.split(" GGUF")[0]])
        print("\n  In LM Studio: load the model, open the Developer/Server tab,")
        print("  and click Start Server (port 1234).")
    else:
        print("  No local model runner detected. Install one of these (free):")
        print("    - LM Studio:  https://lmstudio.ai   (easiest, has a UI)")
        print("    - Ollama:     https://ollama.com     (command line)")
        print(f"\n  Then download a model similar to: {rec.label}")
        provider = ask("Which will you use? (lmstudio/ollama)", "lmstudio").lower()
        if provider == "ollama":
            config["llm_provider"] = "ollama"
            config["llm_base_url"] = "http://127.0.0.1:11434/v1"
        else:
            config["llm_provider"] = "lmstudio"
            config["llm_base_url"] = "http://127.0.0.1:1234/v1"


def run_stream(command):
    print(f"\n  Running: {' '.join(command)}\n")
    try:
        subprocess.run(command, check=False)
    except FileNotFoundError:
        print("  Could not find that tool on your PATH; download the model manually.")


def identity_and_exports(config: dict):
    print("\n" + LINE)
    print(" Step 2 of 4 - Your identity in the data")
    print(LINE)
    print("  Enter your name EXACTLY as it appears in your messages")
    print("  (this is how the tool tells your messages from everyone else's).")
    display = ask("  Your display name", config.get("owner_display_name") or "")
    print("  If your name appears differently across Facebook/Instagram,")
    print("  list every spelling separated by commas (else just repeat it).")
    variants = ask("  All name spellings", display)
    names = [part.strip() for part in variants.split(",") if part.strip()]
    if display and display not in names:
        names.insert(0, display)
    config["owner_display_name"] = display or "You"
    config["owner_names"] = names

    print("\n" + LINE)
    print(" Step 3 of 4 - Your export files")
    print(LINE)
    target = export_dir()
    target.mkdir(parents=True, exist_ok=True)
    print("  Request your data from Facebook/Instagram in HTML format,")
    print("  unzip it, and place the export folder(s) here:")
    print(f"    {target}")
    print("  (Folders usually look like 'facebook-yourname-...' etc.)")
    custom = ask("  Or paste a different folder path (optional)", "")
    if custom:
        config["export_dir"] = str(Path(custom).expanduser())
    input("\n  Put your export folder(s) in place, then press Enter to continue...")


def build_archive():
    print("\n" + LINE)
    print(" Step 4 of 4 - Building your private archive")
    print(LINE)
    import ingest
    import embed
    ingest.main()
    embed.build()


def main():
    config = load_config()
    welcome()
    hardware_and_model(config)
    identity_and_exports(config)
    config["configured"] = True
    save_config(config)
    print("\n  Saved settings to config.json")
    try:
        build_archive()
    except SystemExit as exc:
        print(f"\n  Setup paused: {exc}")
        print("  Add your export folder(s) and run run.bat again.")
        config["configured"] = False
        save_config(config)
        sys.exit(1)
    print("\n" + LINE)
    print(" Setup complete. Launching the app...")
    print(LINE)


if __name__ == "__main__":
    main()
