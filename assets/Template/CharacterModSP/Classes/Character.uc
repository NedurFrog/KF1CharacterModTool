class Character extends PlayerRecordClass;

#exec obj load file="Character_A.ukx"
#exec obj load file="Character_T.utx"

simulated static function xUtil.PlayerRecord FillPlayerRecord()
{
	local xUtil.PlayerRecord PRE;

	PRE.Species = Class'CharacterModSP.CharacterSpecies';
	PRE.MeshName = string(Mesh'Character');
	PRE.BodySkinName = string(Shader'Character_T.Character_Shader');
	PRE.FaceSkinName = string(Shader'Character_T.Character_Shader');
	PRE.Portrait = Texture'Character_T.Character_Portrait';
	PRE.TextName = "";
	PRE.VoiceClassName = string(Class'CharacterModSP.CharacterVoicePack');
	PRE.Sex = "M";
	PRE.Menu = "SP";
	PRE.Skeleton = string(Mesh'British_Soldier1');
	PRE.Ragdoll = "British_Soldier1";
	return PRE;
}