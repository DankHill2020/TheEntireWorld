// Keep node inspection independent of the large animation/physics wrapper unit.
#include "AIStudioBridgeLibrary.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

#if WITH_EDITOR
#include "BlueprintActionDatabase.h"
#include "BlueprintActionFilter.h"
#include "BlueprintNodeSpawner.h"
#include "BlueprintNodeTemplateCache.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "UObject/Package.h"
#endif

static FString AIStudioNodeInspectionJson(const TSharedRef<FJsonObject>& Object)
{
    FString Output;
    const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Output);
    FJsonSerializer::Serialize(Object, Writer);
    return Output;
}

FString UAIStudioBridgeLibrary::DescribeBlueprintNodeAction(
    UBlueprint* Blueprint,
    FName GraphName,
    const FString& NodeWithCategory)
{
    const TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
    Root->SetStringField(TEXT("capability"), TEXT("describe_blueprint_node_action"));
    Root->SetBoolField(TEXT("ok"), false);
    Root->SetStringField(TEXT("graph_name"), GraphName.ToString());
    Root->SetStringField(TEXT("palette_action"), NodeWithCategory);

#if WITH_EDITOR
    if (!Blueprint)
    {
        Root->SetStringField(TEXT("error"), TEXT("Blueprint was null."));
        return AIStudioNodeInspectionJson(Root);
    }

    UEdGraph* SourceGraph = nullptr;
    TArray<UEdGraph*> Graphs;
    Graphs.Append(Blueprint->UbergraphPages);
    Graphs.Append(Blueprint->FunctionGraphs);
    Graphs.Append(Blueprint->MacroGraphs);
    Graphs.Append(Blueprint->DelegateSignatureGraphs);
    for (UEdGraph* Graph : Graphs)
    {
        if (Graph && Graph->GetFName() == GraphName)
        {
            SourceGraph = Graph;
            break;
        }
    }
    if (!SourceGraph)
    {
        Root->SetStringField(TEXT("error"), TEXT("The requested graph was not found."));
        return AIStudioNodeInspectionJson(Root);
    }

    const int32 OriginalNodeCount = SourceGraph->Nodes.Num();
    const bool bPackageDirtyBefore = Blueprint->GetOutermost()->IsDirty();
    FBlueprintActionFilter Filter;
    FBlueprintActionContext& FilterContext = Filter.Context;
    FilterContext.Graphs.Add(SourceGraph);
    FilterContext.Blueprints.Add(Blueprint);

    TArray<TSharedPtr<FJsonValue>> MatchValues;
    const FBlueprintActionDatabase::FActionRegistry& Registry =
        FBlueprintActionDatabase::Get().GetAllActions();
    for (auto Iterator(Registry.CreateConstIterator()); Iterator; ++Iterator)
    {
        UObject* ActionObject = Iterator->Key.ResolveObjectPtr();
        if (!ActionObject)
        {
            continue;
        }
        for (const UBlueprintNodeSpawner* Spawner : Iterator->Value)
        {
            if (!Spawner)
            {
                continue;
            }
            FBlueprintActionInfo ActionInfo(ActionObject, Spawner);
            if (Filter.IsFiltered(ActionInfo))
            {
                continue;
            }
            const FBlueprintActionUiSpec UiSpec = Spawner->GetUiSpec(
                FilterContext,
                ActionInfo.GetBindings());
            const FString QualifiedName = FString::Printf(
                TEXT("%s|%s"),
                *UiSpec.Category.ToString().Replace(TEXT(" "), TEXT("")),
                *UiSpec.MenuName.ToString().Replace(TEXT(" "), TEXT("")));
            if (!QualifiedName.Equals(NodeWithCategory, ESearchCase::CaseSensitive))
            {
                continue;
            }

            const TSharedRef<FJsonObject> Match = MakeShared<FJsonObject>();
            Match->SetStringField(TEXT("palette_action"), QualifiedName);
            Match->SetStringField(TEXT("action_object"), ActionObject->GetPathName());
            Match->SetStringField(TEXT("action_object_class"), ActionObject->GetClass()->GetName());
            Match->SetStringField(TEXT("category"), UiSpec.Category.ToString());
            Match->SetStringField(TEXT("menu_name"), UiSpec.MenuName.ToString());
            Match->SetStringField(TEXT("tooltip"), UiSpec.Tooltip.ToString());
            TArray<TSharedPtr<FJsonValue>> PinValues;
            if (UEdGraphNode* TemplateNode = Spawner->GetTemplateNode(SourceGraph, ActionInfo.GetBindings()))
            {
                // Spawners intentionally leave transient templates partially
                // formed. Allocate pins only on the engine's template outer;
                // some spawners can instead return an existing project node.
                if (TemplateNode->Pins.IsEmpty() &&
                    FBlueprintNodeTemplateCache::IsTemplateOuter(TemplateNode->GetGraph()))
                {
                    TemplateNode->AllocateDefaultPins();
                }
                for (const UEdGraphPin* Pin : TemplateNode->Pins)
                {
                    if (!Pin)
                    {
                        continue;
                    }
                    const TSharedRef<FJsonObject> PinObject = MakeShared<FJsonObject>();
                    PinObject->SetStringField(TEXT("name"), Pin->PinName.ToString());
                    PinObject->SetStringField(TEXT("direction"), Pin->Direction == EGPD_Input ? TEXT("input") : TEXT("output"));
                    PinObject->SetStringField(TEXT("type"), Pin->PinType.PinCategory.ToString());
                    PinObject->SetStringField(TEXT("subtype"), Pin->PinType.PinSubCategory.ToString());
                    PinObject->SetStringField(TEXT("object_type"), Pin->PinType.PinSubCategoryObject.IsValid() ? Pin->PinType.PinSubCategoryObject->GetPathName() : FString());
                    PinObject->SetStringField(TEXT("default_value"), Pin->DefaultValue);
                    PinValues.Add(MakeShared<FJsonValueObject>(PinObject));
                }
            }
            Match->SetArrayField(TEXT("pins"), PinValues);
            Match->SetBoolField(TEXT("pin_probe_required"), PinValues.Num() == 0);
            Match->SetStringField(TEXT("pin_source"), TEXT("engine_template_cache"));
            MatchValues.Add(MakeShared<FJsonValueObject>(Match));
        }
    }

    const bool bOriginalGraphUnchanged = SourceGraph->Nodes.Num() == OriginalNodeCount;
    const bool bDirtyStateUnchanged = Blueprint->GetOutermost()->IsDirty() == bPackageDirtyBefore;
    Root->SetArrayField(TEXT("matches"), MatchValues);
    Root->SetNumberField(TEXT("match_count"), MatchValues.Num());
    Root->SetBoolField(TEXT("original_graph_unchanged"), bOriginalGraphUnchanged);
    Root->SetBoolField(TEXT("package_dirty_state_unchanged"), bDirtyStateUnchanged);
    Root->SetBoolField(
        TEXT("ok"),
        MatchValues.Num() > 0 && bOriginalGraphUnchanged && bDirtyStateUnchanged);
    Root->SetStringField(
        TEXT("python_call"),
        TEXT("unreal.AIStudioBridgeLibrary.describe_blueprint_node_action(blueprint, graph_name, palette_action)"));
    if (MatchValues.Num() == 0)
    {
        Root->SetStringField(TEXT("error"), TEXT("No exact filtered palette action matched."));
    }
#else
    Root->SetStringField(TEXT("error"), TEXT("Tech Connector bridge wrappers are editor-only."));
#endif
    return AIStudioNodeInspectionJson(Root);
}

