<img width="1280" height="720" alt="KF1CMTThumbnail" src="https://github.com/user-attachments/assets/c3d1a5f7-bca0-4ae2-8da6-52e6949b46eb" />
[Video of feature demonstration](https://www.youtube.com/watch?v=8uAix5lq8XM&list=PLeIJ5b8iD2ao&index=1)

# KF1CMT - Killing Floor 1 Character Mod Tool

KF1CMT is a tool made for character modder to streamline the workflow, minimize the tedious process in SDK.
A lot of features are kinda hidden because I want to avoid too many buttons on the UI, but you can discover most of them by left click or right click something.

Client-sided mod made by this mod supports perk progression and it can also create Server Perk mod.


## Requirements
Killing Floor 1 game and Killing Floor 1 SDK (SDK is optional but functions will be limited)


## Feature
**Model**
- Model reimports itself when you alt tab out. If you are weight painting in blender and export the .psk, you will see the change immediately.
- Previews model using in-game animation by right clicking their model.
- Mesh properties matches the KF character automatically, you can scale the character and it will adjust the offset with floor for you to avoid characters clipping or floating.

**Texture**
- Support .png .jpeg .tga .tiff .bmp import, when the texture package gets saved, they will be converted to .dds and store inside .utx. Texture with alpha gets converted to DXT5.
- Can create Shader or Combiner. Shader supports Opacity, Selfillum texture, Combiner will automatically assign weapon_reflection_env so you just need to assign diffuse texture.
- If a non 1:2 texture gets assigned to be portrait, you can crop it to 1:2. It will be saved as 256x512.
- You can preview First person sleeves texture with the preview window which shows you the in-game arm mesh running weapon animations.

**Voice**
- Auto Assign : Reads the file name of your imported sounds and automatically assign them to soundgroups.
- Batch compress sounds into mono, 8bit, or lower hz to save file size.
- Soundgroup without any sound assigned or imported sound that didn't get used anywhere will be marked red.
- If your .uax contains multiple groups, you can select multiple sounds and immediately move them to other groups by right click and select Move to.

**Character**
- "Character" in KF1CMT means it has a mesh from a .ukx, voicelines from a .uax, and two .u for both Client-sided and Server-Perk. (because extending PlayerRecordClass will greylist client-sided mod so I separated them)
- "Character Collection" in KF1CMT means a collection which you can assign multiple characters to. their compile files are stored in only one .u
- Change Character Voicepack : select other voicepack, and the compiled files will be updated to read the new assigned voicepack.
- Export as Client-sided or Server Perk : character mod only for server perk can be converted to client-sided.
- Change Client-sided character slot : drag and drop mod character, and the client-side replacement updates immediately.
