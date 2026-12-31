#pragma once

#include "Kismet/BlueprintFunctionLibrary.h"
#include "AIStudioBridgeSequencerLibrary.generated.h"

class AActor;
class ULevelSequence;

UCLASS()
class AISTUDIOBRIDGE_API UAIStudioBridgeSequencerLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintCallable, CallInEditor, Category="Tech Connector|Sequencer")
    static FString InspectActorPossessable(ULevelSequence* Sequence, FString BindingId, AActor* Actor);

    UFUNCTION(BlueprintCallable, CallInEditor, Category="Tech Connector|Sequencer")
    static FString RestoreBrokenActorPossessable(
        ULevelSequence* Sequence, FString BindingId, AActor* Actor, FString ExpectedFingerprint);
};
