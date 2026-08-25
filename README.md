# BT Batch Downloader

A lightweight desktop client for downloading torrent files and magnet links on Windows.

Built on [libtorrent](https://www.libtorrent.org/) with a plain Tkinter interface. Drop in your `.torrent` files, click Start, and watch every task's progress, speed, and remaining size in one table. Downloads run at full speed with a configurable upload cap, and each torrent stops seeding the moment it finishes.

No installer, no background service, no account. One folder, one executable.

---

## Download

Pre-built Windows binaries are published on the [**Releases**](https://github.com/lofophil/bt-batch-downloader/releases) page.

1. Download `BTDownloader-vX.Y.Z-win64.zip` from the latest release
2. Extract it anywhere — ideally into the folder you want your downloads to land in
3. Run `BTDownloader.exe`

No installation, no dependencies, no Python required. The whole thing lives in one folder and leaves nothing behind on your system.

**Verify the download.** Each release lists a SHA-256 checksum. Confirm the archive matches before running it:

```cmd
certutil -hashfile BTDownloader-v1.0.0-win64.zip SHA256
```

**Two things to expect on first run.** Windows SmartScreen will warn about an unrecognised publisher, because the executable is not code-signed — choose *More info* then *Run anyway*. Windows Firewall will also ask for network permission; allow it on both private and public networks, or inbound peers will not be able to reach you and download speeds will suffer.

Prefer to build it yourself? See [Building from source](#building-from-source) below.

---

## Features

**Adding tasks**

- Add multiple `.torrent` files at once through a file picker
- Drag and drop `.torrent` files straight onto the window (requires the optional `tkinterdnd2` package)
- Paste magnet links, one per line, from a single dialog
- Queue everything up first, then start the whole batch with one click

**Downloading**

- Up to **30 concurrent torrents**, adjustable at any time from the interface
- **Unlimited download rate** — no throttling applied
- **Configurable upload cap**, default 500 KB/s, changeable while running
- **Stops seeding immediately on completion** — the finished torrent is removed from the session and the downloaded files are left untouched on disk
- Peer discovery through DHT, Local Service Discovery, UPnP, and NAT-PMP, announcing to all trackers and tiers
- Optional **video-only filter** that skips samples, `.nfo` files, and cover images inside a torrent
- **Resume support** — partial progress is written to a `.resume` folder and picked up automatically when the same torrent is added again

**Monitoring**

Every task gets a live row showing:

| Column | Description |
| --- | --- |
| Name | Torrent name |
| Total size | Size of the files actually selected for download |
| Progress | Visual bar plus exact percentage |
| Downloaded | How much has landed on disk |
| Remaining | How many MB are left |
| Download speed | Current payload rate |
| Upload | Current upload rate |
| Peers | Connected peer count |
| ETA | Estimated time remaining |
| Elapsed | Time since the task was added |
| State | Queued, fetching metadata, checking, downloading, paused, or finished |

A status bar totals the aggregate download and upload rates, and a log panel records every add, completion, and error.

**Managing tasks**

- Pause and resume individual torrents
- Remove a task while keeping the files
- Remove a task and delete its files
- Open the download folder directly from the interface

---

## Requirements

Running a release build requires nothing but Windows 10 or 11 — Python is not needed.

To run from source or build your own executable:

- Windows 10 or 11
- Python **3.9 – 3.12, 64-bit** (32-bit will not work — libtorrent ships no 32-bit wheels)

---

## Running from source

```bash
git clone https://github.com/lofophil/bt-batch-downloader.git
cd bt-batch-downloader

pip install libtorrent
pip install tkinterdnd2      # optional, enables drag and drop

python bt_downloader_gui.py
```

---

## Building from source

Double-click **`build.bat`**. It checks your Python installation, installs the dependencies (falling back to a mirror if the default index is unreachable), runs PyInstaller, and reports where the result landed.

The output appears in `dist\BTDownloader\`:

```
dist\BTDownloader\
├── BTDownloader.exe     ← launch this
└── _internal\           ← dependencies, keep alongside the exe
```

Move the whole `BTDownloader` folder wherever you like and run the executable. **Downloads are saved next to the executable by default**, so placing it inside your intended download directory means there is nothing to configure.

If a single-file executable is preferred, run **`build_onefile.bat`** instead. Be aware of the trade-off: a one-file build unpacks roughly 40 MB into a temporary directory on every launch, adding 5–15 seconds of startup delay, and self-extracting executables trigger antivirus heuristics far more often. The folder build is faster and cleaner.

Everything from either build is written to `build_log.txt` for troubleshooting.

---

## Usage

1. **Set the download folder.** Click *Browse*, choose a directory, then click *Apply*. The default is the folder containing the executable.
2. **Add torrents.** Drag `.torrent` files onto the drop area, use *Select torrent files*, or paste magnet links. Items collect in the pending list.
3. **Click Start.** Tasks move into the main table and begin downloading.
4. **Adjust while running.** Concurrency, upload cap, and the video-only filter all take effect immediately after clicking *Apply* — no restart needed.

---

## Configuration notes

**Upload cap.** The default of 500 KB/s is a starting point, not a universal answer. BitTorrent uses a tit-for-tat exchange, so peers throttle clients that give nothing back; setting the cap too low will slow your downloads rather than speed them up. Setting it too high is worse — saturating your upstream link starves TCP acknowledgements and drags download speed down hard. Measure your actual upload bandwidth and set the cap to roughly 50–70 percent of it.

**Concurrency.** The 30-torrent ceiling exists because it was requested, not because it is optimal. Each torrent maintains dozens of TCP connections, so 30 active tasks can mean well over a thousand sockets — enough to exhaust the NAT table on consumer routers and to thrash the disk with scattered random writes. In practice 5–8 concurrent torrents usually yields higher total throughput. Start low and increase only if it helps.

**Firewall.** The client listens on port 6881. Allow it through Windows Firewall on both private and public networks when prompted; otherwise inbound peers cannot reach you and your available peer pool shrinks considerably.

**Antivirus.** PyInstaller output is a frequent source of false positives, particularly with domestic Chinese antivirus products. If the executable disappears after a build, check the quarantine area and add the build directory to your trust list.

**Private trackers.** This client stops seeding as soon as a download completes. Private trackers enforce share ratios and will penalise or ban accounts that behave this way. Use a conventional client for those sites.

---

## Known limitations

- Settings are not persisted between sessions — the download folder, concurrency, and upload cap return to their defaults on each launch
- The task list is not restored automatically on startup; resume data is preserved, but the torrent must be added again to continue
- No global scheduler, bandwidth calendar, or RSS support
- Windows-focused; the Python source runs on Linux and macOS, but the build scripts target Windows only

---

## Project layout

```
bt_downloader_gui.py    Application: download engine and interface
build.bat               Build launcher (folder mode)
build_onefile.bat       Build launcher (single-file mode)
build_exe.py            Build logic: environment checks, dependencies, PyInstaller
```

---

## Legal notice

This is a general-purpose BitTorrent client. It ships with no content, no index, no tracker list, and no search function of any kind. What you download with it is entirely your responsibility.

Distributing or obtaining copyrighted material without authorisation is unlawful in most jurisdictions. Use this software only for content you have the right to download and share — Linux distributions, open datasets, public-domain media, and material you own or have been licensed to access.

---

## License

MIT
