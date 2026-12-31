FString UAIStudioBridgeLibrary::CreatePoseSearchSchema(
    const FString& SkeletonPath,
    const FString& AssetPath,
    int32 SampleRate)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("create_pose_search_schema"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.create_pose_search_schema(skeleton_path, asset_path, sample_rate)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    USkeleton* Skeleton = Cast<USkeleton>(AIStudioLoadAssetObject(SkeletonPath));
    if (!Skeleton || AssetPath.IsEmpty())
    {
        Root->SetStringField(TEXT("status"), Skeleton ? TEXT("invalid_asset_path") : TEXT("skeleton_not_found"));
        return AIStudioJsonString(Root);
    }
    const FString PackageName = AIStudioPackageNameFromAssetPath(AssetPath);
    UPackage* Package = CreatePackage(*PackageName);
    UPoseSearchSchema* Schema = Package
        ? NewObject<UPoseSearchSchema>(Package, FName(*AIStudioAssetNameFromAssetPath(AssetPath)), RF_Public | RF_Standalone | RF_Transactional)
        : nullptr;
    if (!Schema)
    {
        Root->SetStringField(TEXT("status"), TEXT("asset_create_failed"));
        return AIStudioJsonString(Root);
    }
    Schema->Modify();
    Schema->SampleRate = FMath::Clamp(SampleRate, 1, 240);
    Schema->AddSkeleton(Skeleton);
    Schema->PostEditChange();
    FAssetRegistryModule::AssetCreated(Schema);
    const bool bSaved = AIStudioSaveAssetPackage(Schema);
    Root->SetBoolField(TEXT("ok"), bSaved && Schema->GetRoledSkeletons().Num() == 1);
    Root->SetStringField(TEXT("status"), bSaved ? TEXT("created_and_saved") : TEXT("save_failed"));
    Root->SetStringField(TEXT("asset_path"), Schema->GetPathName());
    Root->SetNumberField(TEXT("sample_rate"), Schema->SampleRate);
    Root->SetNumberField(TEXT("skeleton_count"), Schema->GetRoledSkeletons().Num());
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::AddPoseSearchSchemaChannel(
    const FString& SchemaPath,
    const FString& ChannelClassPath,
    const FString& SettingsJson)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("add_pose_search_schema_channel"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.add_pose_search_schema_channel(schema_path, channel_class_path, settings_json)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    UPoseSearchSchema* Schema = Cast<UPoseSearchSchema>(AIStudioLoadAssetObject(SchemaPath));
    UClass* ChannelClass = LoadClass<UPoseSearchFeatureChannel>(nullptr, *ChannelClassPath);
    if (!Schema || !ChannelClass || !ChannelClass->IsChildOf(UPoseSearchFeatureChannel::StaticClass()))
    {
        Root->SetStringField(TEXT("status"), Schema ? TEXT("channel_class_not_found") : TEXT("schema_not_found"));
        return AIStudioJsonString(Root);
    }
    UPoseSearchFeatureChannel* Channel = NewObject<UPoseSearchFeatureChannel>(Schema, ChannelClass, NAME_None, RF_Transactional);
    TArray<FString> Errors;
    TSharedPtr<FJsonObject> Settings = AIStudioParseJsonObject(SettingsJson.IsEmpty() ? TEXT("{}") : SettingsJson);
    Schema->Modify();
    Channel->Modify();
    const bool bApplied = Settings.IsValid() && AIStudioSetPropertiesFromJson(Channel, Settings, Errors);
    Schema->AddChannel(Channel);
    Schema->PostEditChange();
    const bool bSaved = AIStudioSaveAssetPackage(Schema);
    Root->SetBoolField(TEXT("ok"), bSaved && bApplied && Errors.IsEmpty());
    Root->SetStringField(TEXT("status"), bSaved ? (Errors.IsEmpty() ? TEXT("channel_added_and_saved") : TEXT("property_errors")) : TEXT("save_failed"));
    Root->SetStringField(TEXT("channel_class"), Channel->GetClass()->GetPathName());
    Root->SetNumberField(TEXT("channel_count"), Schema->GetChannels().Num());
    TArray<TSharedPtr<FJsonValue>> ErrorValues;
    for (const FString& Error : Errors)
    {
        ErrorValues.Add(MakeShared<FJsonValueString>(Error));
    }
    Root->SetArrayField(TEXT("property_errors"), ErrorValues);
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::CreatePoseSearchDatabase(const FString& SchemaPath, const FString& AssetPath)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("create_pose_search_database"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.create_pose_search_database(schema_path, asset_path)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    UPoseSearchSchema* Schema = Cast<UPoseSearchSchema>(AIStudioLoadAssetObject(SchemaPath));
    if (!Schema || AssetPath.IsEmpty())
    {
        Root->SetStringField(TEXT("status"), Schema ? TEXT("invalid_asset_path") : TEXT("schema_not_found"));
        return AIStudioJsonString(Root);
    }
    const FString PackageName = AIStudioPackageNameFromAssetPath(AssetPath);
    UPackage* Package = CreatePackage(*PackageName);
    UPoseSearchDatabase* Database = Package
        ? NewObject<UPoseSearchDatabase>(Package, FName(*AIStudioAssetNameFromAssetPath(AssetPath)), RF_Public | RF_Standalone | RF_Transactional)
        : nullptr;
    if (!Database)
    {
        Root->SetStringField(TEXT("status"), TEXT("asset_create_failed"));
        return AIStudioJsonString(Root);
    }
    Database->Modify();
    Database->Schema = Schema;
    Database->PostEditChange();
    FAssetRegistryModule::AssetCreated(Database);
    const bool bSaved = AIStudioSaveAssetPackage(Database);
    Root->SetBoolField(TEXT("ok"), bSaved && Database->Schema == Schema);
    Root->SetStringField(TEXT("status"), bSaved ? TEXT("created_and_saved") : TEXT("save_failed"));
    Root->SetStringField(TEXT("asset_path"), Database->GetPathName());
    Root->SetStringField(TEXT("schema_path"), Schema->GetPathName());
    Root->SetNumberField(TEXT("animation_count"), Database->GetNumAnimationAssets());
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::AddPoseSearchAnimation(const FString& DatabasePath, const FString& AnimationPath)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("add_pose_search_animation"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.add_pose_search_animation(database_path, animation_path)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    UPoseSearchDatabase* Database = Cast<UPoseSearchDatabase>(AIStudioLoadAssetObject(DatabasePath));
    UObject* Animation = AIStudioLoadAssetObject(AnimationPath);
    if (!Database || !Animation)
    {
        Root->SetStringField(TEXT("status"), Database ? TEXT("animation_not_found") : TEXT("database_not_found"));
        return AIStudioJsonString(Root);
    }
    for (int32 Index = 0; Index < Database->GetNumAnimationAssets(); ++Index)
    {
        if (Database->GetAnimationAsset(Index) == Animation)
        {
            Root->SetBoolField(TEXT("ok"), true);
            Root->SetStringField(TEXT("status"), TEXT("already_present"));
            Root->SetNumberField(TEXT("animation_count"), Database->GetNumAnimationAssets());
            return AIStudioJsonString(Root);
        }
    }
    Database->Modify();
    FPoseSearchDatabaseAnimationAsset Entry;
    Entry.AnimAsset = Animation;
    Database->AddAnimationAsset(Entry);
    Database->PostEditChange();
    const bool bSaved = AIStudioSaveAssetPackage(Database);
    Root->SetBoolField(TEXT("ok"), bSaved);
    Root->SetStringField(TEXT("status"), bSaved ? TEXT("animation_added_and_saved") : TEXT("save_failed"));
    Root->SetNumberField(TEXT("animation_count"), Database->GetNumAnimationAssets());
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::RemovePoseSearchAnimation(const FString& DatabasePath, const FString& AnimationPath)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("remove_pose_search_animation"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.remove_pose_search_animation(database_path, animation_path)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    UPoseSearchDatabase* Database = Cast<UPoseSearchDatabase>(AIStudioLoadAssetObject(DatabasePath));
    UObject* Animation = AIStudioLoadAssetObject(AnimationPath);
    if (!Database || !Animation)
    {
        Root->SetStringField(TEXT("status"), Database ? TEXT("animation_not_found") : TEXT("database_not_found"));
        return AIStudioJsonString(Root);
    }
    int32 FoundIndex = INDEX_NONE;
    for (int32 Index = 0; Index < Database->GetNumAnimationAssets(); ++Index)
    {
        if (Database->GetAnimationAsset(Index) == Animation)
        {
            FoundIndex = Index;
            break;
        }
    }
    if (FoundIndex == INDEX_NONE)
    {
        Root->SetStringField(TEXT("status"), TEXT("animation_not_present"));
        return AIStudioJsonString(Root);
    }
    Database->Modify();
    Database->RemoveAnimationAssetAt(FoundIndex);
    Database->PostEditChange();
    const bool bSaved = AIStudioSaveAssetPackage(Database);
    Root->SetBoolField(TEXT("ok"), bSaved);
    Root->SetStringField(TEXT("status"), bSaved ? TEXT("animation_removed_and_saved") : TEXT("save_failed"));
    Root->SetNumberField(TEXT("animation_count"), Database->GetNumAnimationAssets());
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

FString UAIStudioBridgeLibrary::QualifyPoseSearchDecisions(
    const FString& DatabasePath,
    const TArray<int32>& QueryPoseIndices)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("qualify_pose_search_decisions"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.qualify_pose_search_decisions(database_path, query_pose_indices)"));
    Root->SetBoolField(TEXT("ok"), false);
#if WITH_EDITOR
    UPoseSearchDatabase* Database = Cast<UPoseSearchDatabase>(AIStudioLoadAssetObject(DatabasePath));
    if (!Database || !Database->Schema)
    {
        Root->SetStringField(TEXT("status"), Database ? TEXT("schema_not_found") : TEXT("database_not_found"));
        return AIStudioJsonString(Root);
    }

    const UE::PoseSearch::EAsyncBuildIndexResult BuildResult =
        UE::PoseSearch::FAsyncPoseSearchDatabasesManagement::RequestAsyncBuildIndex(
            Database,
            UE::PoseSearch::ERequestAsyncBuildFlag::ContinueRequest |
            UE::PoseSearch::ERequestAsyncBuildFlag::WaitForCompletion);
    Root->SetStringField(
        TEXT("index_build_status"),
        BuildResult == UE::PoseSearch::EAsyncBuildIndexResult::Success ? TEXT("success") :
        BuildResult == UE::PoseSearch::EAsyncBuildIndexResult::InProgress ? TEXT("in_progress") : TEXT("failed"));
    const UE::PoseSearch::FSearchIndex& SearchIndex = Database->GetSearchIndex();
    const int32 NumPoses = SearchIndex.GetNumPoses();
    const int32 Cardinality = Database->Schema->SchemaCardinality;
    if (NumPoses <= 0 || Cardinality <= 0 || SearchIndex.IsValuesEmpty())
    {
        Root->SetStringField(TEXT("status"), TEXT("search_index_not_ready"));
        Root->SetNumberField(TEXT("pose_count"), NumPoses);
        Root->SetNumberField(TEXT("cardinality"), Cardinality);
        return AIStudioJsonString(Root);
    }

    TArray<TSharedPtr<FJsonValue>> PoseRows;
    PoseRows.Reserve(NumPoses);
    for (int32 PoseIndex = 0; PoseIndex < NumPoses; ++PoseIndex)
    {
        TArray<float> ReconstructionBuffer;
        const TConstArrayView<float> PoseValues = SearchIndex.GetPoseValuesSafe(PoseIndex, ReconstructionBuffer);
        TArray<TSharedPtr<FJsonValue>> ValueRows;
        ValueRows.Reserve(PoseValues.Num());
        for (const float Value : PoseValues)
        {
            ValueRows.Add(MakeShared<FJsonValueNumber>(Value));
        }
        PoseRows.Add(MakeShared<FJsonValueArray>(ValueRows));
    }

    TArray<TSharedPtr<FJsonValue>> WeightRows;
    WeightRows.Reserve(SearchIndex.WeightsSqrt.Num());
    for (const float Value : SearchIndex.WeightsSqrt)
    {
        WeightRows.Add(MakeShared<FJsonValueNumber>(Value));
    }

    TArray<int32> EffectiveQueries = QueryPoseIndices;
    if (EffectiveQueries.IsEmpty())
    {
        const int32 QueryCount = FMath::Min(12, NumPoses);
        for (int32 QueryIndex = 0; QueryIndex < QueryCount; ++QueryIndex)
        {
            EffectiveQueries.Add(QueryCount == 1 ? 0 : FMath::RoundToInt(
                static_cast<double>(QueryIndex) * static_cast<double>(NumPoses - 1) /
                static_cast<double>(QueryCount - 1)));
        }
    }

    TArray<TSharedPtr<FJsonValue>> DecisionRows;
    bool bAllValid = true;
    for (const int32 RequestedPoseIndex : EffectiveQueries)
    {
        FMemMark SearchMemoryScope(FMemStack::Get());
        const int32 QueryPoseIndex = FMath::Clamp(RequestedPoseIndex, 0, NumPoses - 1);
        TArray<float> ReconstructionBuffer;
        const TConstArrayView<float> QueryValues = SearchIndex.GetPoseValuesSafe(QueryPoseIndex, ReconstructionBuffer);
        UE::PoseSearch::FSearchContext SearchContext(
            0.0f,
            FFloatInterval(0.0f, 0.0f),
            FPoseSearchEvent());
        FChooserEvaluationContext AnimationContext;
        UE::PoseSearch::FPoseHistory PoseHistory;
        PoseHistory.Initialize_AnyThread(2, -1.0f);
        SearchContext.AddRole(UE::PoseSearch::DefaultRole, &AnimationContext, &PoseHistory);
        UE::PoseSearch::FSearchResult ContinuingResult;
        ContinuingResult.PoseIdx = QueryPoseIndex;
        ContinuingResult.Database = Database;
        ContinuingResult.SetAssetTime(Database->GetRealAssetTime(QueryPoseIndex));
        UE::PoseSearch::FDatabasePoseIdx ContinuingValuesIndex;
        ContinuingValuesIndex.PoseIdx = QueryPoseIndex;
        ContinuingValuesIndex.Database = Database;
        SearchContext.UpdateContinuingPoseSearchResult(ContinuingResult, ContinuingValuesIndex);
        SearchContext.SetUseCachedChannelData(true);
        const UE::PoseSearch::FSearchResult SearchResult = Database->Search(SearchContext);
        const bool bValid = SearchResult.IsValid();
        bAllValid &= bValid;

        const TSharedRef<FJsonObject> Decision = MakeShared<FJsonObject>();
        Decision->SetNumberField(TEXT("query_pose_index"), QueryPoseIndex);
        Decision->SetStringField(TEXT("query_kind"), TEXT("indexed"));
        TArray<TSharedPtr<FJsonValue>> QueryValueRows;
        for (const float Value : QueryValues)
        {
            QueryValueRows.Add(MakeShared<FJsonValueNumber>(Value));
        }
        Decision->SetArrayField(TEXT("query_values"), QueryValueRows);
        Decision->SetBoolField(TEXT("valid"), bValid);
        Decision->SetNumberField(TEXT("selected_pose_index"), SearchResult.PoseIdx);
        Decision->SetNumberField(TEXT("asset_time_seconds"), bValid && SearchResult.IsAssetTimeValid() ? SearchResult.GetAssetTime() : -1.0f);
        Decision->SetNumberField(TEXT("cost"), bValid ? static_cast<float>(SearchResult.PoseCost) : MAX_flt);
        if (bValid)
        {
            if (const UE::PoseSearch::FSearchIndexAsset* SearchAsset = SearchIndex.GetAssetForPoseSafe(SearchResult.PoseIdx))
            {
                Decision->SetNumberField(TEXT("source_asset_index"), SearchAsset->GetSourceAssetIdx());
                if (UObject* AnimationAsset = Database->GetAnimationAsset(SearchAsset->GetSourceAssetIdx()))
                {
                    Decision->SetStringField(TEXT("animation_path"), AnimationAsset->GetPathName());
                }
            }
        }
        DecisionRows.Add(MakeShared<FJsonValueObject>(Decision));
    }

    for (int32 QueryIndex = 0; QueryIndex + 1 < EffectiveQueries.Num(); ++QueryIndex)
    {
        FMemMark SearchMemoryScope(FMemStack::Get());
        const int32 PoseIndexA = FMath::Clamp(EffectiveQueries[QueryIndex], 0, NumPoses - 1);
        const int32 PoseIndexB = FMath::Clamp(EffectiveQueries[QueryIndex + 1], 0, NumPoses - 1);
        TArray<float> ReconstructionA;
        TArray<float> ReconstructionB;
        const TConstArrayView<float> ValuesA = SearchIndex.GetPoseValuesSafe(PoseIndexA, ReconstructionA);
        const TConstArrayView<float> ValuesB = SearchIndex.GetPoseValuesSafe(PoseIndexB, ReconstructionB);
        if (ValuesA.Num() != Cardinality || ValuesB.Num() != Cardinality)
        {
            bAllValid = false;
            continue;
        }
        TArray<float> QueryValues;
        QueryValues.SetNumUninitialized(Cardinality);
        for (int32 Dimension = 0; Dimension < Cardinality; ++Dimension)
        {
            const float Blend = 0.37f;
            const float Base = FMath::Lerp(ValuesA[Dimension], ValuesB[Dimension], Blend);
            const float Perturbation = ((Dimension % 5) - 2) * 0.00037f;
            QueryValues[Dimension] = Base + Perturbation;
        }

        UE::PoseSearch::FSearchContext SearchContext(
            0.0f,
            FFloatInterval(0.0f, 0.0f),
            FPoseSearchEvent());
        SearchContext.AddNewFeatureVectorBuilder(Database->Schema);
        TArrayView<float> EditableQuery = SearchContext.EditFeatureVector();
        if (EditableQuery.Num() != QueryValues.Num())
        {
            bAllValid = false;
            continue;
        }
        FMemory::Memcpy(EditableQuery.GetData(), QueryValues.GetData(), QueryValues.Num() * sizeof(float));
        const UE::PoseSearch::FSearchResult SearchResult = Database->Search(SearchContext);
        const bool bValid = SearchResult.IsValid();
        bAllValid &= bValid;

        const TSharedRef<FJsonObject> Decision = MakeShared<FJsonObject>();
        Decision->SetNumberField(TEXT("query_pose_index"), -1);
        Decision->SetStringField(TEXT("query_kind"), TEXT("off_index_blend_perturb"));
        Decision->SetNumberField(TEXT("anchor_pose_a"), PoseIndexA);
        Decision->SetNumberField(TEXT("anchor_pose_b"), PoseIndexB);
        TArray<TSharedPtr<FJsonValue>> QueryValueRows;
        for (const float Value : QueryValues)
        {
            QueryValueRows.Add(MakeShared<FJsonValueNumber>(Value));
        }
        Decision->SetArrayField(TEXT("query_values"), QueryValueRows);
        Decision->SetBoolField(TEXT("valid"), bValid);
        Decision->SetNumberField(TEXT("selected_pose_index"), SearchResult.PoseIdx);
        Decision->SetNumberField(TEXT("asset_time_seconds"), bValid && SearchResult.IsAssetTimeValid() ? SearchResult.GetAssetTime() : -1.0f);
        Decision->SetNumberField(TEXT("cost"), bValid ? static_cast<float>(SearchResult.PoseCost) : MAX_flt);
        if (bValid)
        {
            if (const UE::PoseSearch::FSearchIndexAsset* SearchAsset = SearchIndex.GetAssetForPoseSafe(SearchResult.PoseIdx))
            {
                Decision->SetNumberField(TEXT("source_asset_index"), SearchAsset->GetSourceAssetIdx());
                if (UObject* AnimationAsset = Database->GetAnimationAsset(SearchAsset->GetSourceAssetIdx()))
                {
                    Decision->SetStringField(TEXT("animation_path"), AnimationAsset->GetPathName());
                }
            }
        }
        DecisionRows.Add(MakeShared<FJsonValueObject>(Decision));
    }

    Root->SetBoolField(TEXT("ok"), bAllValid && !DecisionRows.IsEmpty());
    Root->SetStringField(TEXT("status"), bAllValid && !DecisionRows.IsEmpty() ? TEXT("searched") : TEXT("search_failed"));
    Root->SetStringField(TEXT("database_path"), Database->GetPathName());
    Root->SetNumberField(TEXT("pose_count"), NumPoses);
    Root->SetNumberField(TEXT("cardinality"), Cardinality);
    Root->SetArrayField(TEXT("weights_sqrt"), WeightRows);
    Root->SetArrayField(TEXT("pose_values"), PoseRows);
    Root->SetArrayField(TEXT("decisions"), DecisionRows);
#else
    Root->SetStringField(TEXT("status"), TEXT("editor_only"));
#endif
    return AIStudioJsonString(Root);
}

