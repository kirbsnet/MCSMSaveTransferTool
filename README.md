# MCSMSaveTransferTool
Effectively, the result of doing open heart surgery without any understanding of the procedure or how to do the procedure, however the patient wakes up with zero injuries.

## What is this tool?

Minecraft: Story Mode Season Two supports transferring a save from Minecraft: Story Mode in order to allow keeping the same continuity and choices throughout the game. **However, this does not support cross region or cross platform transfers.**
This tool was created in order to fulfill that need simply because I had finished Minecraft: Story Mode and wanted to transfer to Season 2, however it was two different regions.

## Requirements
* **Python 3.10** python3-tk required only if using the GUI.
* **Decrypted Save Files:** The tool transfers via two saves and finding the events in the saves, therefore it requires the save from both games. 

## Usage

### GUI Mode
Run with no arguments to launch the graphical interface:
```
python3 MCSMSaveTransferTool.py
```

0. If you are **restoring**, click the restore mode button before proceeding.

1a. Select your decrypted **Season 1** and **Season 2** (must have at least one saved game slot) save folder and choose the source slot (`1–4`).

1b. If you are **restoring**, only select the **Season 2** and **.bak** file.

2a. Click **Convert & Inject**. A backup (`.bak`) is saved *outside* your Season 2 folder, and a clean `<folder>_patched.zip` is generated automatically.

2b. If you are **restoring**, click **Restore Backup to S2**.

### CLI Mode (not reccommended) for injecting
```
python3 MCSMSaveTransferTool.py --s1 /path/to/S1_decrypted --s1-slot 4 --s2 /path/to/S2_decrypted --s2-slot 1
```
*Pass `--no-zip` if you do not want an automatic archive created.*

### CLI Mode (not reccommended) for restoring
```
python3 MCSMSaveTransferTool.py --s2 /path/to/S2_decrypted --s2-slot 1 --restore-bak /path/to/backup.bak
```
*Pass `--no-zip` if you do not want an automatic archive created.*

## This tool was created with AI. The tool was confirmed working by humans, and most likely will work on your save files. It makes a backup before doing any editing and if there are any bugs, feel free to make a bug report.
