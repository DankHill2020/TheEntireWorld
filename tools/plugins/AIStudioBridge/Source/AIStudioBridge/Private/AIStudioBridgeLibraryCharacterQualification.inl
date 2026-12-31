#if WITH_EDITOR
namespace
{
TSharedRef<FJsonObject> AIStudioRunChaosProjectileScenario(bool bUseCcd, int32 MaxSubsteps)
{
    TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
    Result->SetBoolField(TEXT("ccd"), bUseCcd);
    Result->SetNumberField(TEXT("maximum_substeps"), MaxSubsteps);
    UPhysicsSettings* Settings = GetMutableDefault<UPhysicsSettings>();
    const bool bPriorSubstepping = Settings->bSubstepping;
    const float PriorDelta = Settings->MaxSubstepDeltaTime;
    const int32 PriorSteps = Settings->MaxSubsteps;
    ON_SCOPE_EXIT
    {
        Settings->bSubstepping = bPriorSubstepping;
        Settings->MaxSubstepDeltaTime = PriorDelta;
        Settings->MaxSubsteps = PriorSteps;
    };
    Settings->bSubstepping = MaxSubsteps > 1;
    Settings->MaxSubstepDeltaTime = 1.0f / 240.0f;
    Settings->MaxSubsteps = FMath::Max(1, MaxSubsteps);

    static int32 QualificationWorldIndex = 0;
    const FName WorldName(*FString::Printf(TEXT("TCChaosQualification_%d"), ++QualificationWorldIndex));
    UWorld* World = UWorld::CreateWorld(EWorldType::Game, false, WorldName);
    if (!World)
    {
        Result->SetBoolField(TEXT("ok"), false);
        Result->SetStringField(TEXT("error"), TEXT("Could not create Chaos qualification world."));
        return Result;
    }
    FWorldContext& WorldContext = GEngine->CreateNewWorldContext(EWorldType::Game);
    WorldContext.SetCurrentWorld(World);
    ON_SCOPE_EXIT
    {
        GEngine->DestroyWorldContext(World);
        World->DestroyWorld(false);
    };
    UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
    if (!Cube)
    {
        Result->SetBoolField(TEXT("ok"), false);
        Result->SetStringField(TEXT("error"), TEXT("Could not load the Chaos qualification mesh."));
        return Result;
    }
    auto AddCube = [World, Cube](const TCHAR* Name, const FVector& Location, const FVector& Scale, bool bDynamic) -> UStaticMeshComponent*
    {
        FActorSpawnParameters SpawnParameters;
        SpawnParameters.Name = FName(Name);
        AActor* Actor = World->SpawnActor<AActor>(AActor::StaticClass(), Location, FRotator::ZeroRotator, SpawnParameters);
        if (!Actor) return nullptr;
        UStaticMeshComponent* Component = NewObject<UStaticMeshComponent>(Actor, TEXT("Body"));
        Actor->SetRootComponent(Component);
        Component->SetStaticMesh(Cube);
        Component->SetWorldScale3D(Scale);
        Component->SetCollisionProfileName(TEXT("BlockAll"));
        Component->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
        Component->SetMobility(EComponentMobility::Movable);
        Component->RegisterComponent();
        Component->SetSimulatePhysics(bDynamic);
        Component->SetEnableGravity(false);
        return Component;
    };
    const auto Wall = AddCube(TEXT("TC_ChaosWall"), FVector::ZeroVector, FVector(0.025f, 3.0f, 3.0f), false);
    const auto Projectile = AddCube(TEXT("TC_ChaosProjectile"), FVector(-500.0f, 0.0f, 0.0f), FVector(0.1f), true);
    if (!Wall || !Projectile)
    {
        Result->SetBoolField(TEXT("ok"), false);
        Result->SetStringField(TEXT("error"), TEXT("Could not create the Chaos test bodies."));
        return Result;
    }
    Projectile->SetUseCCD(bUseCcd);
    Projectile->SetPhysicsLinearVelocity(FVector(60000.0f, 0.0f, 0.0f));
    World->BeginPlay();
    for (int32 Frame = 0; Frame < 24; ++Frame)
    {
        World->Tick(LEVELTICK_All, 1.0f / 60.0f);
    }
    const FVector FinalPosition = Projectile->GetComponentLocation();
    const FVector FinalVelocity = Projectile->GetPhysicsLinearVelocity();
    Result->SetBoolField(TEXT("ok"),
        FMath::IsFinite(FinalPosition.X) && FMath::IsFinite(FinalPosition.Y) && FMath::IsFinite(FinalPosition.Z) &&
        FMath::IsFinite(FinalVelocity.X) && FMath::IsFinite(FinalVelocity.Y) && FMath::IsFinite(FinalVelocity.Z));
    Result->SetNumberField(TEXT("final_x"), FinalPosition.X);
    Result->SetNumberField(TEXT("final_speed"), FinalVelocity.Size());
    Result->SetBoolField(TEXT("crossed_wall"), FinalPosition.X > 20.0f);
    return Result;
}
}
#endif

FString UAIStudioBridgeLibrary::QualifyChaosCcdAndSubstepping()
{
    TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetBoolField(TEXT("ok"), false);
    Root->SetStringField(TEXT("capability"), TEXT("qualify_chaos_ccd_and_substepping"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.qualify_chaos_ccd_and_substepping()"));
#if WITH_EDITOR
    Root->SetStringField(TEXT("backend"), TEXT("Chaos"));
    if (!GEngine || !IsInGameThread())
    {
        Root->SetStringField(TEXT("error"), TEXT("Chaos qualification requires the editor game thread."));
        return AIStudioJsonString(Root);
    }
    const TSharedRef<FJsonObject> Discrete = AIStudioRunChaosProjectileScenario(false, 1);
    const TSharedRef<FJsonObject> Ccd = AIStudioRunChaosProjectileScenario(true, 1);
    const TSharedRef<FJsonObject> Substepped = AIStudioRunChaosProjectileScenario(true, 8);
    Root->SetObjectField(TEXT("discrete"), Discrete);
    Root->SetObjectField(TEXT("ccd"), Ccd);
    Root->SetObjectField(TEXT("substepped"), Substepped);
    const bool bOk = Discrete->GetBoolField(TEXT("ok")) && Ccd->GetBoolField(TEXT("ok")) &&
        Substepped->GetBoolField(TEXT("ok"));
    Root->SetBoolField(TEXT("ok"), bOk);
    Root->SetBoolField(TEXT("ccd_prevented_tunneling"),
        bOk && Discrete->GetBoolField(TEXT("crossed_wall")) && !Ccd->GetBoolField(TEXT("crossed_wall")));
#else
    Root->SetStringField(TEXT("error"), TEXT("This operation requires Unreal Editor."));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::QualifyControlRigExecution(const FString& ControlRigBlueprintPath)
{
    TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetBoolField(TEXT("ok"), false);
    Root->SetStringField(TEXT("capability"), TEXT("qualify_control_rig_execution"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.qualify_control_rig_execution(control_rig_blueprint_path)"));
#if WITH_EDITOR
    Root->SetStringField(TEXT("asset"), ControlRigBlueprintPath);

    UControlRigBlueprint* Blueprint = LoadObject<UControlRigBlueprint>(nullptr, *ControlRigBlueprintPath);
    if (!Blueprint || !Blueprint->GeneratedClass)
    {
        Root->SetStringField(TEXT("error"), TEXT("Control Rig blueprint or generated class is unavailable."));
        return AIStudioJsonString(Root);
    }

    UControlRig* Rig = NewObject<UControlRig>(GetTransientPackage(), Blueprint->GeneratedClass);
    if (!Rig)
    {
        Root->SetStringField(TEXT("error"), TEXT("Could not instantiate the generated Control Rig class."));
        return AIStudioJsonString(Root);
    }

    Rig->Initialize(true);
    Rig->RequestInit();
    Rig->Execute(FRigUnit_BeginExecution::EventName);

    URigHierarchy* Hierarchy = Rig->GetHierarchy();
    const FRigElementKey ControlKey(TEXT("hand_r_ctrl"), ERigElementType::Control);
    const FRigElementKey BoneKey(TEXT("hand_r"), ERigElementType::Bone);
    const FTransform Expected(FQuat::Identity, FVector(137.0, 41.0, 23.0), FVector::OneVector);
    if (!Hierarchy || !Hierarchy->Contains(ControlKey) || !Hierarchy->Contains(BoneKey))
    {
        Root->SetStringField(TEXT("error"), TEXT("Expected production fixture control or bone is missing."));
    }
    else
    {
        const FVector Before = Hierarchy->GetGlobalTransform(BoneKey, false).GetTranslation();
        Rig->SetControlGlobalTransform(ControlKey.Name, Expected, false);
        const bool bExecuted = Rig->Execute(FRigUnit_BeginExecution::EventName);
        const FVector After = Hierarchy->GetGlobalTransform(BoneKey, false).GetTranslation();
        const double Error = FVector::Distance(After, Expected.GetTranslation());
        const bool bChanged = FVector::Distance(After, Before) > 0.01;
        Root->SetBoolField(TEXT("executed"), bExecuted);
        Root->SetBoolField(TEXT("observable_output_changed"), bChanged);
        Root->SetNumberField(TEXT("observable_output_error"), Error);
        Root->SetBoolField(TEXT("ok"), bExecuted && bChanged && Error <= 0.01);
    }

#else
    Root->SetStringField(TEXT("error"), TEXT("This operation requires Unreal Editor."));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::SampleAnimationPose(
    const FString& AnimationPath,
    float NormalizedTime,
    const TArray<FName>& BoneNames,
    bool bUseRawData)
{
    TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetBoolField(TEXT("ok"), false);
    Root->SetStringField(TEXT("capability"), TEXT("sample_animation_pose"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.sample_animation_pose(animation_path, normalized_time, bone_names, use_raw_data)"));
#if WITH_EDITOR
    UAnimSequence* Animation = Cast<UAnimSequence>(AIStudioLoadAssetObject(AnimationPath));
    if (!Animation || !Animation->GetSkeleton())
    {
        Root->SetStringField(TEXT("error"), TEXT("Animation or skeleton could not be loaded."));
        return AIStudioJsonString(Root);
    }

    const FReferenceSkeleton& Reference = Animation->GetSkeleton()->GetReferenceSkeleton();
    const float ClampedNormalizedTime = FMath::Clamp(NormalizedTime, 0.0f, 1.0f);
    const double SampleTime = static_cast<double>(ClampedNormalizedTime) * Animation->GetPlayLength();
    const FAnimExtractContext Context(SampleTime, false, FDeltaTimeRecord(), false);
    TArray<FTransform> ComponentTransforms;
    ComponentTransforms.SetNum(Reference.GetNum());
    for (int32 BoneIndex = 0; BoneIndex < Reference.GetNum(); ++BoneIndex)
    {
        FTransform LocalTransform = FTransform::Identity;
        Animation->GetBoneTransform(LocalTransform, FSkeletonPoseBoneIndex(BoneIndex), Context, bUseRawData);
        const int32 ParentIndex = Reference.GetParentIndex(BoneIndex);
        ComponentTransforms[BoneIndex] = ParentIndex >= 0
            ? LocalTransform * ComponentTransforms[ParentIndex]
            : LocalTransform;
    }

    TSharedRef<FJsonObject> Positions = MakeShared<FJsonObject>();
    int32 SampledBoneCount = 0;
    for (const FName BoneName : BoneNames)
    {
        const int32 BoneIndex = Reference.FindBoneIndex(BoneName);
        if (!ComponentTransforms.IsValidIndex(BoneIndex))
        {
            continue;
        }
        const FVector Position = ComponentTransforms[BoneIndex].GetTranslation();
        TArray<TSharedPtr<FJsonValue>> Values;
        Values.Add(MakeShared<FJsonValueNumber>(Position.X));
        Values.Add(MakeShared<FJsonValueNumber>(Position.Y));
        Values.Add(MakeShared<FJsonValueNumber>(Position.Z));
        Positions->SetArrayField(BoneName.ToString(), Values);
        ++SampledBoneCount;
    }
    Root->SetBoolField(TEXT("ok"), SampledBoneCount > 0);
    Root->SetStringField(TEXT("animation_path"), Animation->GetPathName());
    Root->SetNumberField(TEXT("normalized_time"), ClampedNormalizedTime);
    Root->SetNumberField(TEXT("sample_time_seconds"), SampleTime);
    Root->SetNumberField(TEXT("play_length_seconds"), Animation->GetPlayLength());
    Root->SetNumberField(TEXT("sampled_bone_count"), SampledBoneCount);
    Root->SetObjectField(TEXT("positions"), Positions);
#else
    Root->SetStringField(TEXT("error"), TEXT("This operation requires Unreal Editor."));
#endif
    return AIStudioJsonString(Root);
}

