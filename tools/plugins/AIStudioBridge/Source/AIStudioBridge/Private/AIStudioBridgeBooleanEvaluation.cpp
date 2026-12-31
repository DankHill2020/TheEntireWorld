#include "AIStudioBridgeLibrary.h"
#include "AIStudioBridgeReflection.h"
#include "Components/ActorComponent.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Character.h"
#include "GameFramework/Pawn.h"
#include "Misc/ScopeExit.h"
#include "Misc/Guid.h"
#include "EdGraph/EdGraph.h"
#include "K2Node_CallFunction.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"
#include "K2Node_Knot.h"
#include "K2Node_VariableGet.h"
#include "EdGraphNode_Comment.h"
#include "Kismet/KismetMathLibrary.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonReader.h"
#include "UObject/StrongObjectPtr.h"
#include "UObject/StructOnScope.h"
#include "UObject/UnrealType.h"

FString UAIStudioBridgeLibrary::EvaluateBlueprintBooleanGate(
    UBlueprint* Blueprint, FName FunctionName, const FString& CasesJson)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetBoolField(TEXT("ok"), false);
    Root->SetStringField(TEXT("capability"), TEXT("evaluate_blueprint_boolean_gate"));
    Root->SetStringField(TEXT("python_call"), TEXT("unreal.AIStudioBridgeLibrary.evaluate_blueprint_boolean_gate(blueprint, function_name, cases_json)"));
#if WITH_EDITOR
    auto Fail = [&Root](const FString& Error)
    {
        Root->SetStringField(TEXT("error"), Error);
        return AIStudioJsonString(Root);
    };
    UClass* Class = Blueprint ? Blueprint->GeneratedClass : nullptr;
    const bool bActor = Class && Class->IsChildOf(AActor::StaticClass());
    if (!Class || (!bActor && !Class->IsChildOf(UActorComponent::StaticClass())) || Class->HasAnyClassFlags(CLASS_Abstract))
    {
        return Fail(TEXT("Boolean gate evaluation requires a concrete compiled Actor or ActorComponent Blueprint."));
    }
    UClass* NativeBase = Class;
    while (NativeBase && NativeBase->HasAnyClassFlags(CLASS_CompiledFromBlueprint)) NativeBase = NativeBase->GetSuperClass();
    if (NativeBase != UActorComponent::StaticClass() && NativeBase != AActor::StaticClass() &&
        NativeBase != APawn::StaticClass() && NativeBase != ACharacter::StaticClass())
    {
        return Fail(TEXT("Gate evaluation refuses custom native constructors; use an Actor, Pawn, Character or ActorComponent-based Blueprint."));
    }
    if (bActor)
    {
        // Teardown must not invoke arbitrary Blueprint lifecycle handlers when
        // the isolated preview instances are destroyed after this read-only
        // query. Deferred construction already prevents construction/BeginPlay.
        for (const FName Event : {FName(TEXT("ReceiveDestroyed")), FName(TEXT("ReceiveEndPlay"))})
        {
            const UFunction* Handler = Class->FindFunctionByName(Event);
            if (Handler && Handler->GetOwnerClass()->HasAnyClassFlags(CLASS_CompiledFromBlueprint))
                return Fail(TEXT("Isolated gate evaluation refuses Blueprint teardown-event overrides; use a side-effect-free ActorComponent gate."));
        }
    }
    UEdGraph* Graph = nullptr;
    for (UEdGraph* Candidate : Blueprint->FunctionGraphs)
    {
        if (Candidate && Candidate->GetFName() == FunctionName)
        {
            Graph = Candidate;
            break;
        }
    }
    if (!Graph || Graph->Nodes.Num() > 256)
    {
        return Fail(TEXT("Inspect a local function graph of at most 256 nodes before evaluating it."));
    }
    // The inspector is safe to expose as a query only because execution is
    // restricted to direct Boolean reads and side-effect-free Boolean math.
    // Reject even disconnected unsafe nodes rather than infer reachability.
    for (UEdGraphNode* Node : Graph->Nodes)
    {
        if (!Node) return Fail(TEXT("The function contains an unavailable node."));
        if (Node->IsA<UK2Node_FunctionEntry>() || Node->IsA<UK2Node_FunctionResult>() ||
            Node->IsA<UK2Node_Knot>() || Node->IsA<UEdGraphNode_Comment>()) continue;
        if (const UK2Node_VariableGet* Get = Cast<UK2Node_VariableGet>(Node))
        {
            const FProperty* Property = Get->GetPropertyForVariable();
            if (Property && CastField<FBoolProperty>(Property) && Get->VariableReference.IsSelfContext()) continue;
        }
        else if (const UK2Node_CallFunction* Call = Cast<UK2Node_CallFunction>(Node))
        {
            const UFunction* Called = Call->GetTargetFunction();
            bool bBooleanOnly = Called && Called->GetOwnerClass() == UKismetMathLibrary::StaticClass() &&
                Called->HasAllFunctionFlags(FUNC_BlueprintPure);
            if (Called)
            {
                for (TFieldIterator<FProperty> It(Called); It; ++It)
                {
                    if (It->HasAnyPropertyFlags(CPF_Parm) && !CastField<FBoolProperty>(*It)) bBooleanOnly = false;
                }
            }
            if (bBooleanOnly) continue;
        }
        return Fail(FString::Printf(TEXT("Gate evaluation refuses unsupported or potentially side-effecting node: %s"), *Node->GetName()));
    }
    UFunction* Function = Class->FindFunctionByName(FunctionName);
    FBoolProperty* ReturnProperty = nullptr;
    if (!Function) return Fail(TEXT("The compiled function is unavailable."));
    for (TFieldIterator<FProperty> It(Function); It; ++It)
    {
        if (!It->HasAnyPropertyFlags(CPF_Parm)) continue;
        if (!It->HasAnyPropertyFlags(CPF_ReturnParm) || !(ReturnProperty = CastField<FBoolProperty>(*It)))
        {
            return Fail(TEXT("Gate evaluation accepts only no-argument functions with a Boolean return."));
        }
    }
    if (!ReturnProperty) return Fail(TEXT("The function has no Boolean return value."));
    TArray<TSharedPtr<FJsonValue>> Cases;
    const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(CasesJson);
    if (!FJsonSerializer::Deserialize(Reader, Cases) || Cases.IsEmpty() || Cases.Num() > 64)
    {
        return Fail(TEXT("Supply between one and 64 Boolean evaluation cases."));
    }
    // Validate the entire case matrix before constructing or invoking anything.
    const TSharedRef<FJsonObject> Metadata = MakeShared<FJsonObject>();
    UObject* Defaults = Class->GetDefaultObject();
    for (const TSharedPtr<FJsonValue>& Value : Cases)
    {
        if (!Value.IsValid() || Value->Type != EJson::Object) return Fail(TEXT("Each case must be an object."));
        const TSharedPtr<FJsonObject> Case = Value->AsObject();
        const TSharedPtr<FJsonObject>* Properties = nullptr;
        bool Expected = false;
        if (!Case->TryGetObjectField(TEXT("properties"), Properties) || !Case->TryGetBoolField(TEXT("expected"), Expected))
        {
            return Fail(TEXT("Each case requires Boolean properties and an expected Boolean result."));
        }
        for (const auto& Pair : (*Properties)->Values)
        {
            FBoolProperty* Property = FindFProperty<FBoolProperty>(Class, FName(*Pair.Key));
            if (!Property || !Pair.Value.IsValid() || Pair.Value->Type != EJson::Boolean)
            {
                return Fail(TEXT("Case properties must name actual Boolean members on this Blueprint."));
            }
            const TSharedRef<FJsonObject> Member = MakeShared<FJsonObject>();
            Member->SetBoolField(TEXT("default_value"), Property->GetPropertyValue_InContainer(Defaults));
            Member->SetBoolField(TEXT("instance_editable"), !Property->HasAnyPropertyFlags(CPF_DisableEditOnInstance));
            Metadata->SetObjectField(Pair.Key, Member);
        }
    }
    TArray<TSharedPtr<FJsonValue>> Results;
    bool bAllPassed = true;
    // Never spawn evaluation actors in the user's level. Deferred construction
    // prevents Blueprint construction scripts, registration and BeginPlay.
    const FName EvaluationWorldName(*("TCBooleanPreview_" + FGuid::NewGuid().ToString(EGuidFormats::Digits)));
    UWorld* EvaluationWorld = bActor ? UWorld::CreateWorld(EWorldType::EditorPreview, false, EvaluationWorldName, GetTransientPackage(), false) : nullptr;
    TStrongObjectPtr<UWorld> EvaluationWorldLifetime(EvaluationWorld);
    ON_SCOPE_EXIT
    {
        if (EvaluationWorld)
        {
            EvaluationWorld->DestroyWorld(false);
            if (EvaluationWorld->IsRooted()) EvaluationWorld->RemoveFromRoot();
            EvaluationWorld->MarkAsGarbage();
        }
    };
    if (bActor && !EvaluationWorld) return Fail(TEXT("Could not create an isolated evaluation world."));
    for (const TSharedPtr<FJsonValue>& Value : Cases)
    {
        const TSharedPtr<FJsonObject> Case = Value->AsObject();
        FActorSpawnParameters Spawn;
        Spawn.ObjectFlags = RF_Transient;
        Spawn.bDeferConstruction = true;
        Spawn.bHideFromSceneOutliner = true;
        Spawn.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
        TStrongObjectPtr<UObject> Instance(bActor ? static_cast<UObject*>(EvaluationWorld->SpawnActor<AActor>(Class, FTransform::Identity, Spawn)) :
            NewObject<UObject>(GetTransientPackage(), Class, NAME_None, RF_Transient));
        if (!Instance.IsValid()) return Fail(TEXT("Could not create a transient evaluation instance."));
        for (const auto& Pair : Case->GetObjectField(TEXT("properties"))->Values)
        {
            FindFProperty<FBoolProperty>(Class, FName(*Pair.Key))->SetPropertyValue_InContainer(Instance.Get(), Pair.Value->AsBool());
        }
        FStructOnScope Parameters(Function);
        Instance->ProcessEvent(Function, Parameters.GetStructMemory());
        const bool Actual = ReturnProperty->GetPropertyValue_InContainer(Parameters.GetStructMemory());
        const bool Expected = Case->GetBoolField(TEXT("expected"));
        const TSharedRef<FJsonObject> Row = MakeShared<FJsonObject>();
        Row->SetObjectField(TEXT("properties"), Case->GetObjectField(TEXT("properties")));
        Row->SetBoolField(TEXT("actual"), Actual);
        Row->SetBoolField(TEXT("expected"), Expected);
        Row->SetBoolField(TEXT("passed"), Actual == Expected);
        Results.Add(MakeShared<FJsonValueObject>(Row));
        bAllPassed &= Actual == Expected;
        if (AActor* Actor = Cast<AActor>(Instance.Get())) EvaluationWorld->DestroyActor(Actor);
        else Instance->MarkAsGarbage();
    }
    Root->SetBoolField(TEXT("ok"), bAllPassed);
    Root->SetArrayField(TEXT("cases"), Results);
    Root->SetObjectField(TEXT("member_metadata"), Metadata);
    Root->SetStringField(TEXT("execution"), TEXT("actual_blueprint_vm_on_transient_instances"));
    Root->SetBoolField(TEXT("class_defaults_written"), false);
    Root->SetBoolField(TEXT("isolated_world"), bActor);
    Root->SetBoolField(TEXT("construction_scripts_executed"), false);
#else
    Root->SetStringField(TEXT("error"), TEXT("This operation requires Unreal Editor."));
#endif
    return AIStudioJsonString(Root);
}
