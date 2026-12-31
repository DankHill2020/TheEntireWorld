#include "AIStudioBridgeLibrary.h"
#include "AIStudioBridgeReflection.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "ScopedTransaction.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "UObject/UnrealType.h"
#include "UObject/Package.h"
#include "Runtime/Launch/Resources/Version.h"
#include "Animation/Skeleton.h"
#include "Components/SkeletalMeshComponent.h"
#include "Animation/AnimInstance.h"
#include "Engine/World.h"
#include "Engine/Engine.h"
#include "GameFramework/Actor.h"
#include "Misc/MemStack.h"
#include "PoseSearch/PoseSearchDatabase.h"
#include "PoseSearch/PoseSearchContext.h"
#include "PoseSearch/PoseSearchDerivedData.h"
#include "PoseSearch/PoseSearchEvent.h"
#include "PoseSearch/PoseSearchFeatureChannel.h"
#include "PoseSearch/PoseSearchHistory.h"
#include "PoseSearch/PoseSearchIndex.h"
#include "PoseSearch/PoseSearchSchema.h"
#include "IObjectChooser.h"

// UE 5.8 exposes FSearchContext::AddNewFeatureVectorBuilder but does not export
// FCachedQuery's trivial constructor from PoseSearch. Keep this adapter pinned
// to 5.8 so editor automation can submit real off-index feature vectors to
// UPoseSearchDatabase::Search without duplicating the search implementation.
#if ENGINE_MAJOR_VERSION == 5 && ENGINE_MINOR_VERSION == 8
namespace UE::PoseSearch
{
FCachedQuery::FCachedQuery(const UPoseSearchSchema* InSchema)
    : Schema(InSchema)
{
    check(InSchema);
    Values.SetNumZeroed(InSchema->SchemaCardinality);
}
}
#endif

#include "AIStudioBridgeLibraryPoseSearch.inl"
