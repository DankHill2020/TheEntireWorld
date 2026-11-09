using UnrealBuildTool;

public class AIStudioBridge : ModuleRules
{
    public AIStudioBridge(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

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
            "PoseSearch",
            "PoseSearchEditor",
            "Slate",
            "SlateCore"
        });
    }
}
