using UnrealBuildTool;

public class AIStudioBridge : ModuleRules
{
    public AIStudioBridge(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        // Keep heavy editor domains separate; unity compilation defeats the
        // bounded-memory split and makes small bridge updates rebuild everything.
        bUseUnity = false;

        PublicDependencyModuleNames.AddRange(new string[]
        {
            "Core",
            "CoreUObject",
            "Engine",
            "InputCore",
            "Niagara",
            "PhysicsCore",
            "UMG"
        });

        PrivateDependencyModuleNames.AddRange(new string[]
        {
            "UnrealEd",
            "UMGEditor",
            "BlueprintGraph",
            "Chooser",
            "ControlRig",
            "ControlRigDeveloper",
            "AnimGraph",
            "AnimGraphRuntime",
            "AssetTools",
            "AudioEditor",
            "Json",
            "JsonUtilities",
            "AIGraph",
            "AIModule",
            "BehaviorTreeEditor",
            "NiagaraEditor",
            "PhysicsUtilities",
            "SkeletalMeshEditor",
            "PoseSearch",
            "PoseSearchEditor",
            "LevelSequence",
            "MovieScene",
            "UniversalObjectLocator",
            "Slate",
            "SlateCore"
        });
    }
}
