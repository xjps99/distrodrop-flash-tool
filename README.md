# DistroDrop Flash Tool

Browse 550+ Linux and BSD distributions, pick one, and DistroDrop finds the right image for your hardware, downloads it, **checks the publisher's signature or checksum**, and writes it to a USB drive. All of that happens in one window.

> **Beta:** flashing erases the selected drive. Try it with a spare USB stick first.

![Browsing the distribution catalog](docs/screenshots/1-browse.png)

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/2-details.png" alt="Distribution details"><br><sub><b>Distro details</b>: base, desktops, architectures and category at a glance.</sub></td>
    <td width="50%"><img src="docs/screenshots/3-images.png" alt="Image picker"><br><sub><b>Pick an image</b>: matched to your hardware, one marked Recommended; <b>signed</b> means DistroDrop will check the publisher's OpenPGP signature.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/4-drive.png" alt="Drive selection"><br><sub><b>Choose a USB drive</b>: only removable drives are listed, and drives that are too small are disabled.</sub></td>
    <td><img src="docs/screenshots/5-confirm.png" alt="Erase confirmation"><br><sub><b>Confirm</b>: you have to type <code>ERASE</code> before anything is written.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/6-flashing.png" alt="Flashing progress"><br><sub><b>Flash</b>: download, signature/checksum check, then write, with live speed and time remaining.</sub></td>
    <td><img src="docs/screenshots/7-done.png" alt="Done, signed"><br><sub><b>Done</b>: the verification badge (here <b>Signed by Linux Mint</b>), the image's full SHA-256 with Copy and Compare buttons, and boot tips for your machine.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/8-unverified.png" alt="Unverified image confirmation"><br><sub><b>Can't be verified?</b> DistroDrop stops before writing and asks. Compare the SHA-256 on the project's site, then decide.</sub></td>
    <td><img src="docs/screenshots/9-find-download.png" alt="Find the download page"><br><sub><b>Nothing found?</b> Open the project's download page, paste its address; DistroDrop remembers it and offers to share the fix.</sub></td>
  </tr>
</table>

<sub>The screenshots use sample hardware and drive data. To regenerate them, run <code>docs/screenshots/make_screenshots.py</code>.</sub>

## Support DistroDrop

DistroDrop is free. If it saved you some time and you'd like to help keep it going, you can [buy me a coffee on Ko-fi](https://ko-fi.com/xjps99). The app also has a **Donate** button at the bottom of the sidebar.

## Download and verify

> **DistroDrop is beta software.** It's tested on every change, but you may still run into bugs. If something doesn't work (a download, a flash, a stick that won't boot), please [report it](../../issues/new?template=bug_report.yml). Every report helps make DistroDrop better.

Get the build for your system from the [latest release](../../releases), then check it's genuine before running it (details in [Verifying a DistroDrop download](#verifying-a-distrodrop-download)):

```bash
curl -O https://raw.githubusercontent.com/xjps99/distrodrop-data/main/allowed_signers
ssh-keygen -Y verify -f allowed_signers -I releases@distrodrop -n file \
  -s DistroDrop-<version>-SHA256SUMS.txt.sig < DistroDrop-<version>-SHA256SUMS.txt   # Good "file" signature ... 7JAiY2+jm...
sha256sum -c --ignore-missing DistroDrop-<version>-SHA256SUMS.txt                   # ...AppImage: OK
chmod +x DistroDrop-*-x86_64.AppImage && ./DistroDrop-*-x86_64.AppImage
```

**Opening it on macOS.** The Mac app isn't signed with an Apple Developer ID yet, so macOS blocks it the first time:
- *"Apple could not verify 'DistroDrop'…"*: click **Done**, open **System Settings → Privacy & Security**, click **Open Anyway** next to the DistroDrop message, then open DistroDrop again. (On macOS 14 and earlier you can also right-click the app → **Open**.)
- *"DistroDrop is damaged and can't be opened"*: move it to Applications and run `xattr -dr com.apple.quarantine /Applications/DistroDrop.app`, then open it normally.

**Opening it on Windows.** The .exe isn't code-signed yet, so SmartScreen may say *"Windows protected your PC"*: click **More info → Run anyway**.

## Run from source

You need **Python 3.9+**. For publisher signature checks also install `cryptography` (`pip install cryptography`); without it DistroDrop still verifies SHA-256 checksums. Release builds include everything.

```bash
# Linux / macOS
python3 distrodrop.py

# Windows
py distrodrop.py
```

Or double-click the launcher for your system: `run-linux.sh`, `run-macos.command`, or `run-windows.bat`.

For a native app window instead of a browser tab, also install pywebview (optional):

```bash
pip install pywebview
```

Options: `--browser` (always open in your default browser), `--no-window` (only print the local URL), `--port 8765`.

## How it works

| Step | What happens |
|---|---|
| **1. Distribution** | Shows every distribution from DistroDrop's own catalog: search instantly and filter by base (Debian, Arch, Fedora…), desktop, category and status. Each card shows its base, main desktops, latest version and category. The app never scrapes DistroWatch: the catalog ships inside the app and a newer copy is downloaded at most once a day from the public **[distrodrop-data](https://github.com/xjps99/distrodrop-data)** repo (see *Public data* below). |
| **2. Image** | Probes your machine (CPU architecture, RAM, UEFI/BIOS, Secure Boot, GPU vendor) and finds images in this order: a download page **you saved** for that distro → links **verified by the weekly check** (re-checked before use) → **reviewed** download sources → **[osinfo-db](https://gitlab.com/libosinfo/osinfo-db)** → official release indexes and APIs (Ubuntu and flavours, Fedora, Debian, Mint, Arch, Pop!_OS, openSUSE, Kali, Alma, Rocky, Bazzite, Garuda, Gentoo, Tails, SteamOS, ChromeOS Flex) → a live search of the distro's own download pages, SourceForge feeds, GitHub releases and mirror folders. One image is marked **Recommended**: right architecture, newest stable release, the NVIDIA build when you have an NVIDIA GPU, handheld builds on handhelds, and so on. If nothing is found, a guided box opens the project's download page; paste its address and DistroDrop remembers it and offers to **share the fix**. |
| **3. USB drive** | Lists only removable USB/SD drives (system disks are never shown) and refreshes every 3 s. Any drive that's smaller than the image is disabled, with the reason shown. |
| **4. Flash** | Downloads the ISO from the fastest mirror (a 4-second race of the top three; switches mirror mid-download if one slows to a crawl, keeping what's downloaded; remembers slow servers on your computer), checks it against the published SHA-256, then writes it with the right tool for your OS. You must type `ERASE` to confirm. |

### Flashing backends (auto-detected)

Every platform uses the same built-in writer. It unmounts the stick, writes the image in 4 MB blocks, then **reads the whole drive back and compares it with the image**, so a faulty or fake stick is caught instead of silently failing to boot. Before writing, it asks the operating system itself whether the target is a USB stick or SD card, and refuses anything else, whatever the app's screen sent. It only uses tools that ship with every copy of the OS.

| OS | How it prepares and writes the drive | Administrator rights |
|---|---|---|
| Linux | Unmounts through the kernel, writes the whole disk directly. No `dd` or other distro tools needed. | Your desktop's password dialog (`pkexec` or `run0`); if there isn't one, DistroDrop asks for your password and passes it to `sudo` |
| macOS | `diskutil unmountDisk`, writes the raw `/dev/rdiskN`, ejects when done | macOS administrator password dialog |
| Windows | `diskpart clean`, unbuffered writes to `\\.\PhysicalDriveN` (first block written last, so Windows can't mount half-written partitions) | UAC prompt |

Tested on every change by `.github/workflows/test-writer.yml`, which writes a virtual disk on Linux, macOS and Windows and reads it back independently.

## Public data

Everything the app knows about distributions lives in the public repo [xjps99/distrodrop-data](https://github.com/xjps99/distrodrop-data): `catalog.json` (distros, details, homepage and mirror links), `links.json` (download links verified by the weekly check), `manual-sources.json` (reviewed download sources) and logos.

A weekly GitHub Action (`.github/workflows/data.yml`) crawls DistroWatch once, politely (one page per second), runs the download check against the distros' own sites (never DistroWatch), tests download fixes users have shared, and publishes the results. Shared fixes only reach other users after they pass the automatic test **and** are approved (`approved` label on the issue). The app's per-user traffic to DistroWatch is zero, however many people use it.

## Files

```
distrodrop.py      local server + window launcher
core/scraper.py     DistroWatch scraping, caching, background indexer, offline fallback catalog
core/resolver.py    curated + crawler ISO discovery, hardware-based recommendations
core/hardware.py    CPU / RAM / firmware / GPU probe
core/drives.py      removable-drive enumeration per OS
core/jobs.py        download → SHA-256 verify → flash pipeline with live progress
core/writer.py      the built-in USB writer (Linux, macOS, Windows) with read-back check
core/storage.py     choosing and moving the downloads folder
web/                the UI (HTML/CSS/JS, no build step)
```

Downloaded images go in an `isos` folder inside the app's cache folder by default:
- Linux: `~/.cache/DistroDrop`
- macOS: `~/Library/Application Support/DistroDrop`
- Windows: `%LOCALAPPDATA%\DistroDrop`

To keep them somewhere else, such as a data drive, click **Downloads folder** at the bottom of the sidebar, choose a folder (Browse… opens your system's folder picker), and optionally move the images you already have. **Use default** switches back. If the chosen folder is unavailable, for example an unplugged drive, downloads go to the default folder until it's back. The choice is saved in `settings.json` in the cache folder.

### Verifying a DistroDrop download

Every release includes `DistroDrop-<version>-SHA256SUMS.txt` and, once release signing is set up, its signature `DistroDrop-<version>-SHA256SUMS.txt.sig`.

**1. Check the signature** (proves the checksums came from this project's release workflow). Save [`packaging/allowed_signers`](packaging/allowed_signers) next to the downloads, then:

```
ssh-keygen -Y verify -f allowed_signers -I releases@distrodrop -n file \
  -s DistroDrop-<version>-SHA256SUMS.txt.sig < DistroDrop-<version>-SHA256SUMS.txt
```

It must print `Good "file" signature for releases@distrodrop with ED25519 key SHA256:7JAiY2+jmM8jZL70a8PViylhuyL05iFz4uvpx6kivDU`. `ssh-keygen` ships with Linux, macOS and Windows 10/11.

The release signing key is `ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILTgOBy8EspQCz9B6789IxTFdVJ/Uwi+1r/d+iZvwPvu releases@distrodrop`, fingerprint `SHA256:7JAiY2+jmM8jZL70a8PViylhuyL05iFz4uvpx6kivDU`. It is also published in the public [distrodrop-data](https://github.com/xjps99/distrodrop-data) repo, so you can check it against a second copy.

**2. Check the hash** of the file you downloaded against that list:

- **Linux:** `sha256sum -c --ignore-missing DistroDrop-*-SHA256SUMS.txt`, or in Dolphin: right-click → Properties → **Checksums**, paste the hash
- **macOS:** `shasum -a 256 -c --ignore-missing DistroDrop-*-SHA256SUMS.txt`
- **Windows:** `Get-FileHash .\DistroDrop-*-windows-x64.exe` (PowerShell), or 7-Zip: right-click → CRC SHA → SHA-256

GitHub also shows each file's SHA-256 on the release page.

### How DistroDrop verifies the images it downloads

| Badge | Meaning |
|---|---|
| **Signed** | The publisher's OpenPGP signature checks out. Keys are bundled in the app with fingerprints pinned from each project's official verification page: Ubuntu and its flavours, Debian, Fedora, Linux Mint, Kali, openSUSE, Arch, Tails, AlmaLinux and Rocky. A hacked website can't fake this. |
| **Verified** | Matches the SHA-256 the publisher lists next to the download (or the one DistroDrop's weekly check recorded, if the publisher no longer lists it). |
| **Checksum changed** | The publisher's checksum for the same file differs from the one recorded by the weekly check. You're asked before anything is written. |
| **Not verified** | The project publishes nothing to check against. You're asked before anything is written. |

A bad signature or a checksum mismatch deletes the download and stops. Every image's full SHA-256 is shown with a Copy button and a link to compare it on the project's site.

## Safety notes

- The server listens only on `127.0.0.1`, and every API call needs a random per-session token. Other websites can't trigger a flash.
- Drives are re-checked right before writing, and the write is refused if the image is bigger than the drive.
- **Apple Silicon Macs:** you can make USBs for PCs, but standard x86 ISOs won't boot on M-series Macs.
- If DistroWatch can't be reached, the app falls back to a built-in list of about 30 popular distros.
- **Download links** come first from osinfo-db (GPL-2.0-or-later data, © the libosinfo project). The app downloads the latest release from GitLab, keeps it for a week, and ships a snapshot in `data/osinfo-index.json` (refresh it with `python3 tools/build_osinfo.py`). End-of-life releases are hidden and dead links are skipped. Distros it doesn't cover fall back to the built-in official sources, then to scanning download pages.
- **Distro logos** ship with the app and come from DistroWatch, the [fatduck.org logo collection](https://fatduck.org/gnulinux/distro-logos.en.html), or each project's own website/GitHub icon. Newer ones are fetched from the public data repo. They belong to their respective projects.
- Some projects only offer downloads behind JavaScript pages. In that case use **Use my own ISO / URL** and paste the direct link.

## Packaged builds

| Platform | File | How it's built |
|---|---|---|
| Linux (x86_64 / aarch64) | `DistroDrop-<version>-x86_64.AppImage` | `./packaging/build-appimage.sh` |
| Windows | `DistroDrop-<version>-windows-x64.exe` | `pyinstaller packaging/distrodrop.spec` on Windows |
| macOS (Apple Silicon / Intel) | `DistroDrop.app` | `pyinstaller packaging/distrodrop.spec` on macOS |

An AppImage is a Linux-only format, and PyInstaller can't cross-compile, so each OS's build has to run on that OS. The GitHub Actions workflow in `.github/workflows/build.yml` builds all five targets. Run it from the **Actions** tab ("Run workflow") or push a tag like `v0.1.0-alpha`. A tag also attaches every build to a GitHub Release.

**Running the AppImage:** `chmod +x DistroDrop-*-x86_64.AppImage && ./DistroDrop-*-x86_64.AppImage`. It opens in your browser. Use **Quit DistroDrop** in the sidebar to stop it. The bundle includes its own Python and needs glibc 2.17 or newer, which covers practically every distro from 2014 on. If your system has no FUSE, run it with `--appimage-extract-and-run`.

**macOS:** the app isn't signed, so the first time you open it, right-click it and choose **Open**.

## License

Copyright (C) 2026 Jon Smith.

DistroDrop is free software: you can redistribute it and/or modify it under the terms of the **GNU General Public License, version 3 or (at your option) any later version**, as published by the Free Software Foundation. It is distributed in the hope that it will be useful, but **without any warranty**; without even the implied warranty of merchantability or fitness for a particular purpose. See [LICENSE](LICENSE) for the full text.

Third-party material keeps its own license: osinfo-db data (GPL-2.0-or-later, © the libosinfo project), the Python libraries bundled in the builds (under their own licenses), and distribution names and logos, which are trademarks of their respective owners and are used only to identify them.

The name **DistroDrop** and its logo are not covered by the GPL. You're welcome to fork the code, but please give a modified version a different name.
