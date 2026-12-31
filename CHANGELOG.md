# Changelog

## KF1CMT 0.5

**New**

*Voice*
- Sound player under the voicelines: name, time, progress bar, play/pause, stop and volume.
- Imported voicelines go into the sound group that matches their name, at their numbered place.
- Drop `.wav` files anywhere in the Voice category to import them.
- Right-click voicelines and choose Export to save them as `.wav` files.
- Rename voicelines in place with a double-click or F2.
- Reimport remembers where a voiceline came from. If it doesn't know, it looks for a file with the same name next to your other voicelines.
- Sounds panel: Up and Down move the selected sounds while the mouse is over the panel.
- Sounds panel: drop a voiceline between two sounds to insert it there.

**Changed**

*Voice*
- Rename is no longer in the voiceline right-click menu.
- Deleting a voiceline also removes its entry from the sound groups instead of leaving an empty one.
- The "Assigned to" box appears twice as fast.
- Changing the order of sounds marks the sound group yellow until you save.

*General*
- Rename boxes show the text cursor.

**Fixed**

*Voice*
- Voicelines and sound groups stayed yellow after saving.
- New voicelines that aren't in any sound group are now red.
- After renaming a voiceline and saving, playing it or saving again could fail.
- Importing a file again replaced the voiceline made from it even if that one had been renamed.
- Reimporting a compressed voiceline kept the compressed sound.
- A deleted voicepack could still show its voicelines under "Choose a voicepack ...".

*Model*
- The shader panel stayed open when switching to another category.

## KF1CMT 0.4.1

**New**

*Model*
- Drag a `.psk` into the 3D view and the tool asks whether to add it to the open character pack or to a new one.
- Models can have up to 60,000 triangles.
- Material slots always show the names from your `.psk`. Saving no longer changes them.

*Texture Viewer*
- In packs with two or more characters, your own texture groups and the textures you move between them are saved. Textures shared by several characters can sit directly in the package.
- Rename textures and groups in place, like in Explorer. F2 works too.

**Changed**
- Pictures converted to DXT look sharper. The file size stays the same.
- Exports go into a folder with the character's or collection's name, with `Client Sided` or `Server Perk` inside.
- New voicelines appear in the normal voiceline list, and numbers sort correctly (9, 10, 11).
- The unsaved changes warning has a Quit button instead of Confirm.

**Fixed**
- Texture groups disappeared when switching to another character in the same pack.
- Changing a character's skins, portrait or sleeves and saving didn't update all of its mods and collections.
- A new character could be listed twice in the character menu.
- Some characters with unsaved changes weren't yellow in the character menu.
- Reimporting a `.psk` after saving could lose its textures.
- Large models failed to save in character packs.

## KF1CMT 0.4

**New**

*Model*
- Characters inside a `.u` can be converted into normal `.ukx`, `.utx` and `.uax` files, so you can edit them. Several characters in one `.u` become a collection.
- Right-click a character pack and choose Rename. The `.ukx` and `.utx` are renamed when you save.
- First Person Sleeves: right-click the Texture menu, or a name in it, to export that texture.

*Voice*
- Opening a voicepack shows its loading percentage.

*Character*
- Right-click a mod and choose Rename. Update your server settings afterwards if they use the old name.

**Changed**
- Official first person sleeves are never copied into a character's `.utx`. The mod uses the game's own texture.
- Changing a character's sleeves and saving also updates its mod and the collections it is in.
- Large voicepacks open faster.

**Fixed**

*Model*
- Official first person sleeves chosen for a character didn't show in game. For existing characters, open them, check the sleeves and save again.
- Portraits and sleeves of some characters inside a `.u` didn't show.
- After the first save of a new character, its textures stayed yellow.
- Typing a biography could show the unsaved changes warning on quit.
- Reimporting a mesh could lose its materials when their names started with the character's name.
- Renaming or adding a character in a pack could fail with "UCC built ... instead of ...".

*Voice*
- Some sound groups of other authors' voicepacks were put in the wrong voice slot.

## KF1CMT 0.3.1

**Fixed**
- On some PCs the tool showed "Failed to resolve Python.Runtime.Loader.Initialize" and didn't open.

## KF1CMT 0.3

**New**

*Model*
- Texture Viewer: right-click a texture and choose Properties to see its size and path, and to change its format (DXT1, DXT3 or DXT5).
- Importing a picture with the same name as an existing texture replaces that texture instead of adding a copy.
- Importing a `.psk` with the same name as an existing character reimports that character's mesh.
- "Mesh Reimported!" shows above the character list when a mesh is reimported.
- Space pauses and resumes the animation, for both the model and the first person arms.

*Character*
- Right-click a collection and choose Pack Into One. All its models, textures and voices go into one `.ukx`, one `.utx` and one `.uax`, and the collection uses only those. The characters' own files stay as they are.
- Drag a vanilla character onto another one to move its mod there. If both have a mod, they swap.
- Hovering a mod shows which pack it comes from.

*General*
- Press a letter to jump to the next name that starts with it, in an open menu or in the character lists. In a menu, Enter picks it and Esc closes it.
- Closing the window with unsaved changes lists them and asks first.

**Changed**

*Model*
- Renaming a character pack waits until you save the pack. Saving also updates the mods, collections and vanilla characters that use it. Quitting without saving changes nothing.
- Edited material slots, textures and texture folders are yellow until you save.
- Reimporting a texture keeps its name and everything that uses it.
- Cropped portraits are named `<Character>_Portrait`. Cancelling the crop keeps the old portrait.

*Voice*
- Right-clicking a sound group that has sounds shows Clear.
- Quitting without saving discards unsaved voice edits. The saved voicepack loads next time.
- Voice groups can now start with the same three letters (Saber and SaberAlt).

*Character*
- Several Server Perk-only characters are now made client-sided in one compile instead of one each.
- Preparing a large collection is much faster.
- Characters packed into a collection show once, not beside their originals.
- Long names wrap onto more lines instead of being cut off.
- When a compile fails, the message says why.

**Fixed**

*Model*
- A `.psk` exported again was not always built into the `.ukx` when you saved.
- After its pack was renamed, a single character was saved into a new `<Name>_A.ukx` instead of its own file.
- Renaming a character in a pack left collections and other compiled mods pointing at the old name.
- A rename that fails puts your own script files back as they were.

*Voice*
- A sound with the same name as a sound group could stop the voicepack from compiling.
- Two voice groups with the same prefix could overwrite each other when saved.
- Voicelines that match the saved voicepack no longer show as unsaved.

*Character*
- Client-sided versions of `<Name>ModSP` characters were named `<Name>ModMod` and made again on every use.
- Collections gave some characters another character's portrait, sleeves or skin when they share a package.
- Two skins of one character (Carlotta and BCarlotta) can be in the same collection.
- One character whose textures moved inside their package no longer stops a whole collection from compiling.
- Editing a collection while a member's model is missing now says which one to put back or take out.
- Compiling could overwrite your own source folder of the same package. It is now always put back.
- If the tool is closed by force or crashes while compiling, the next start puts the game folder back in order.

## KF1CMT 0.2

**New**
- Characters stored inside a mod's `.u` can now be opened. You can extract them into a `.ukx` and `.utx`, or view them read-only.
- Right-click empty space in the Mod panel to make a New Character or New Collection.
- Middle-click a vanilla character to view its `.upl`.
- Assigning a mod to a vanilla slot now stays unsaved until you press Save Character List. Undo Changes drops them.
- The weapon list, animation list, Scale bar and character dropdown stay hidden until a model is loaded.
- Startup is a little faster.

**Fixed**
- Vanilla characters overwritten by another mod now restore to the game's own.
- Server Perk-only characters no longer ask for a client-sided version again once it exists.
- Voicepacks inside a `.ukx` no longer show yellow.
- Duplicate voiceline names show a clear yellow warning.
- The Texture Viewer no longer wrongly marks a model's own textures as unused.
- Textures and meshes inside a `.u` are now found.
