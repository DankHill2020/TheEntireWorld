#include "AIStudioBridgeSequencerLibrary.h"

#include "Dom/JsonObject.h"
#include "Editor.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "LevelSequence.h"
#include "Misc/SecureHash.h"
#include "Misc/StringBuilder.h"
#include "MovieScene.h"
#include "MovieSceneBinding.h"
#include "MovieSceneBindingReferences.h"
#include "MovieScenePossessable.h"
#include "MovieSceneTrack.h"
#include "ScopedTransaction.h"
#include "Serialization/JsonSerializer.h"
#include "UObject/Package.h"

namespace
{
FString WriteJson(const TSharedRef<FJsonObject>& Object)
{
    FString Text;
    FJsonSerializer::Serialize(Object, TJsonWriterFactory<>::Create(&Text));
    return Text;
}

FString Failure(const FString& Reason)
{
    const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
    Data->SetBoolField(TEXT("ok"), false);
    Data->SetStringField(TEXT("reason"), Reason);
    return WriteJson(Data);
}

struct FBoundState
{
    FGuid Id;
    UMovieScene* Scene = nullptr;
    UWorld* World = nullptr;
    FMovieSceneBindingReferences* References = nullptr;
    FString Fingerprint;
    FString Name;
    int32 RefCount = 0;
    int32 Matches = 0;
    int32 Resolved = 0;
    int32 Tracks = 0;
    bool bActorInOtherBinding = false;
};

bool Capture(ULevelSequence* Sequence, const FString& IdText, AActor* Actor, FBoundState& State, FString& Error)
{
    if (!IsInGameThread() || !GEditor || GEditor->PlayWorld || !IsValid(Sequence) || !IsValid(Actor)
        || !FGuid::Parse(IdText, State.Id) || !State.Id.IsValid())
    {
        Error = TEXT("Supply a valid level sequence, actor and binding GUID in the editor outside PIE.");
        return false;
    }
    State.World = GEditor->GetEditorWorldContext().World();
    State.Scene = Sequence->GetMovieScene();
    State.References = static_cast<UMovieSceneSequence*>(Sequence)->GetBindingReferences();
    if (!State.World || Actor->GetWorld() != State.World || !State.Scene || !State.References
        || State.Scene->GetPossessableCount() > 512)
    {
        Error = TEXT("Use a loaded editor-world actor and a bounded sequence with native binding references.");
        return false;
    }
    const FMovieScenePossessable* Possessable = State.Scene->FindPossessable(State.Id);
    const FMovieSceneBinding* Binding = State.Scene->FindBinding(State.Id);
    const UClass* Class = Possessable ? Possessable->GetPossessedObjectClass() : nullptr;
    if (!Binding || !Possessable || Possessable->GetParent().IsValid() || !Class || !Actor->IsA(Class)
        || !Sequence->CanPossessObject(*Actor, State.World))
    {
        Error = TEXT("Only a root possessable with a compatible actor class can be repaired.");
        return false;
    }
    State.Name = Possessable->GetName();
    State.Tracks = Binding->GetTracks().Num();
    const auto Refs = State.References->GetReferences(State.Id);
    State.RefCount = Refs.Num();
    if (State.RefCount > 1)
    {
        Error = TEXT("Multi-object bindings need an explicit migration, not a single-actor repair.");
        return false;
    }
    FString Data = Sequence->GetPathName() + TEXT("\n") + State.Id.ToString() + TEXT("\n") + State.Name
        + TEXT("\n") + Actor->GetPathName() + TEXT("\n") + Actor->GetActorGuid().ToString()
        + TEXT("\n") + State.World->GetPathName();
    for (const FMovieSceneBindingReference& Ref : Refs)
    {
        if (Ref.CustomBinding)
        {
            Error = TEXT("Custom or dynamic bindings are not safe for a classic possessable repair.");
            return false;
        }
        TStringBuilder<512> Locator;
        Ref.Locator.ToString(Locator);
        Data += FString::Printf(TEXT("\n%u:%s"), static_cast<uint32>(Ref.ResolveFlags), Locator.ToString());
    }
    for (const UMovieSceneTrack* Track : Binding->GetTracks())
    {
        if (Track) { Data += TEXT("\n") + Track->GetPathName(); }
    }
    const UE::UniversalObjectLocator::FResolveParams Resolve(State.World);
    for (int32 Index=0; Index<State.Scene->GetPossessableCount(); ++Index)
    {
        const FMovieScenePossessable& Other = State.Scene->GetPossessable(Index);
        if (Other.GetParent() == State.Id)
        {
            Error = TEXT("This binding has component children and needs a coordinated repair.");
            return false;
        }
        if (Other.GetParent().IsValid()) { continue; }
        TArray<UObject*, TInlineAllocator<1>> Resolved;
        State.References->ResolveBinding(Other.GetGuid(), Resolve, Resolved);
        if (Other.GetGuid() == State.Id)
        {
            for (const UObject* Obj : Resolved)
            {
                // A locator may briefly return an actor already removed from
                // the level while its UObject is awaiting garbage collection.
                const AActor* ResolvedActor = Cast<AActor>(Obj);
                if (!IsValid(Obj) || (ResolvedActor && (ResolvedActor->IsPendingKillPending()
                    || ResolvedActor->IsActorBeingDestroyed() || ResolvedActor->GetWorld()!=State.World)))
                {
                    continue;
                }
                ++State.Resolved;
                State.Matches += Obj == Actor ? 1 : 0;
                Data += TEXT("\n") + Obj->GetPathName();
            }
        }
        else if (Resolved.Contains(Actor))
        {
            State.bActorInOtherBinding = true;
        }
    }
    Data += State.bActorInOtherBinding ? TEXT("\nother") : TEXT("\nunique");
    const FTCHARToUTF8 Utf8(*Data);
    FSHAHash Hash;
    FSHA1::HashBuffer(Utf8.Get(), Utf8.Length(), Hash.Hash);
    State.Fingerprint = Hash.ToString().ToLower();
    return true;
}

FString Report(const FBoundState& State, AActor* Actor)
{
    const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
    Data->SetBoolField(TEXT("ok"), true);
    Data->SetStringField(TEXT("binding_id"), State.Id.ToString(EGuidFormats::Digits));
    Data->SetStringField(TEXT("binding_name"), State.Name);
    Data->SetStringField(TEXT("actor_path"), Actor->GetPathName());
    Data->SetStringField(TEXT("fingerprint"), State.Fingerprint);
    Data->SetNumberField(TEXT("references"), State.RefCount);
    Data->SetNumberField(TEXT("resolved"), State.Resolved);
    Data->SetNumberField(TEXT("tracks"), State.Tracks);
    Data->SetBoolField(TEXT("matched"), State.RefCount==1 && State.Resolved==1 && State.Matches==1);
    Data->SetBoolField(TEXT("repairable"), State.Resolved==0 && !State.bActorInOtherBinding);
    return WriteJson(Data);
}
}

FString UAIStudioBridgeSequencerLibrary::InspectActorPossessable(ULevelSequence* Sequence, FString BindingId, AActor* Actor)
{
    FBoundState State;
    FString Error;
    return Capture(Sequence, BindingId, Actor, State, Error) ? Report(State, Actor) : Failure(Error);
}

FString UAIStudioBridgeSequencerLibrary::RestoreBrokenActorPossessable(
    ULevelSequence* Sequence, FString BindingId, AActor* Actor, FString ExpectedFingerprint)
{
    FBoundState Before;
    FString Error;
    if (!Capture(Sequence, BindingId, Actor, Before, Error)) { return Failure(Error); }
    if (Before.Fingerprint != ExpectedFingerprint || Before.Resolved || Before.bActorInOtherBinding)
    {
        return Failure(TEXT("The binding changed, is already live, or the actor is used by another binding."));
    }
    const auto PreviousView = Before.References->GetReferences(Before.Id);
    TArray<FMovieSceneBindingReference, TInlineAllocator<1>> Previous;
    Previous.Append(PreviousView.GetData(), PreviousView.Num());
    if ((Before.Scene->GetFlags() & RF_Transient) || Before.Scene->IsReadOnly())
    {
        return Failure(TEXT("The sequence is read-only."));
    }
    const bool bWasDirty = Sequence->GetOutermost()->IsDirty();
    const int32 Possessables = Before.Scene->GetPossessableCount();
    const int32 Bindings = static_cast<const UMovieScene*>(Before.Scene)->GetBindings().Num();
    FScopedTransaction Transaction(FText::FromString(TEXT("Restore Sequencer Actor Reference")));
    Sequence->Modify();
    Sequence->UnbindPossessableObjects(Before.Id);
    Sequence->BindPossessableObject(Before.Id, *Actor, Before.World);

    FBoundState After;
    if (!Capture(Sequence, BindingId, Actor, After, Error)
        || After.RefCount != 1 || After.Resolved != 1 || After.Matches != 1 || After.bActorInOtherBinding
        || After.Scene->GetPossessableCount() != Possessables
        || static_cast<const UMovieScene*>(After.Scene)->GetBindings().Num() != Bindings
        || After.Name != Before.Name || After.Tracks != Before.Tracks)
    {
        Before.References->RemoveBinding(Before.Id);
        for (const FMovieSceneBindingReference& Ref : Previous)
        {
            Before.References->AddBinding(Before.Id, FUniversalObjectLocator(Ref.Locator), Ref.ResolveFlags);
        }
        Transaction.Cancel();
        Sequence->GetOutermost()->SetDirtyFlag(bWasDirty);
        return Failure(TEXT("The replacement did not resolve exactly once. The original reference was restored."));
    }
    Sequence->MarkPackageDirty();
    return Report(After, Actor);
}
