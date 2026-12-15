# KF1CharacterModTool

A desktop tool for Killing Floor 1 character modders. It handles the tedious UCC and UnrealEd steps, so you can go from a mesh to a working in-game character in a few clicks.

## What it does
- **Create and edit characters:** import a .psk, set up materials, portrait and first-person sleeves, then save. Textures, shaders and packages are built for you.
- **Character packs:** keep many characters in one pack. Duplicate, merge, rename and delete them, with unsaved edits kept while you switch packs.
- **Texture viewer:** organise textures, shaders and combiners in groups, and drag them onto material slots.
- **Live 3D preview:** check the model, the portrait and a first-person view with real weapons and animations before you compile.
- **Voice packs:** build voice packs and voice groups, auto-assign voicelines by file name and preview them in the tool.
- **Compile:** compiles the character mod and checks for missing models, textures or voice packs before you ship.

Everything runs on your own game folder. Nothing is uploaded anywhere.

## Requirements
Windows 10 or 11 and a Killing Floor 1 install (found through Steam, or pick the folder once). The tool compiles with the game's own `UCC.exe`. No internet is used.

## Run
- **Built app:** download `KF1CharacterModTool.zip` from Releases, extract it and run `KF1CharacterModTool.exe`.
- **From source:** needs Python, `pip install pywebview pillow`, then run `KF1CharacterModTool.bat`. Build the exe with `BuildExe.bat`.

## Layout
- `src/` - the Python modules (`kf_character_tool.py` is the entry point)
- `web/` - the window UI (HTML, JS, fonts)
- `assets/` - bundled templates and placeholder textures
- `stubs/` - build helper used by `BuildExe.bat`

## License
MIT - see `LICENSE`.
