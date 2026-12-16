# Changelog

## KF1CMT 0.2

**New**
- Characters stored inside a mod's `.u` can now be opened. You can extract them into a `.ukx` and `.utx`, or view them read-only.
- Right-click empty space in the Mod panel to make a New Character or New Collection.
- Middle-click a vanilla character to view its `.upl`.
- The selected character's portrait now shows above its name.
- The Log now shows the app version.

**Changed**
- Assigning a mod to a vanilla slot now stays unsaved until you press Save Character List. Undo Changes drops them.
- Mod names are green when assigned and saved, and yellow when unsaved.
- Only collections have a coloured frame now.
- The weapon list, animation list, Scale bar and character dropdown stay hidden until a model is loaded.
- Server Perk-only characters now get a single warning when you save, and Cancel saves nothing.
- Client-sided compiles show their progress and the file being written.
- Startup is a little faster.

**Fixed**
- Vanilla characters overwritten by another mod now restore to the game's own.
- Server Perk-only characters no longer ask for a client-sided version again once it exists.
- Voicepacks inside a `.ukx` no longer show yellow.
- Duplicate voiceline names show a clear yellow warning.
- The Texture Viewer no longer wrongly marks a model's own textures as unused.
- Textures and meshes inside a `.u` are now found.
- Right-clicking the category buttons no longer looks like a click.
