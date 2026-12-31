#include "AIStudioBridgeReflection.h"
#include "HAL/FileManager.h"
#include "Misc/FeedbackContext.h"
#include "Misc/PackageName.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "UObject/Package.h"
#include "UObject/SavePackage.h"
#include "UObject/UnrealType.h"
#include "UObject/TextProperty.h"

FString AIStudioJsonString(const TSharedRef<FJsonObject>& Object)
{
    FString Output;
    const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Output);
    FJsonSerializer::Serialize(Object, Writer);
    return Output;
}

#if WITH_EDITOR
TSharedPtr<FJsonObject> AIStudioParseJsonObject(const FString& JsonText)
{
    if (JsonText.TrimStartAndEnd().IsEmpty())
    {
        return MakeShared<FJsonObject>();
    }
    TSharedPtr<FJsonObject> Parsed;
    const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(JsonText);
    if (FJsonSerializer::Deserialize(Reader, Parsed) && Parsed.IsValid())
    {
        return Parsed;
    }
    return nullptr;
}

TSharedPtr<FJsonValue> AIStudioParseJsonValueOrString(const FString& JsonText)
{
    TSharedPtr<FJsonValue> Parsed;
    const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(JsonText);
    if (FJsonSerializer::Deserialize(Reader, Parsed) && Parsed.IsValid())
    {
        return Parsed;
    }
    return MakeShared<FJsonValueString>(JsonText);
}

void AIStudioSetJsonValueField(const TSharedRef<FJsonObject>& Object, const FString& FieldName, const FJsonValue* Value)
{
    if (!Value)
    {
        Object->SetStringField(FieldName, TEXT(""));
        return;
    }
    switch (Value->Type)
    {
    case EJson::Boolean:
        Object->SetBoolField(FieldName, Value->AsBool());
        break;
    case EJson::Number:
        Object->SetNumberField(FieldName, Value->AsNumber());
        break;
    case EJson::String:
        Object->SetStringField(FieldName, Value->AsString());
        break;
    default:
        Object->SetStringField(FieldName, TEXT("<complex>"));
        break;
    }
}

FString AIStudioPackageNameFromAssetPath(const FString& AssetPath)
{
    FString PackageName;
    FString AssetName;
    AssetPath.Split(TEXT("."), &PackageName, &AssetName);
    return PackageName.IsEmpty() ? AssetPath : PackageName;
}

FString AIStudioAssetNameFromAssetPath(const FString& AssetPath)
{
    FString PackageName = AIStudioPackageNameFromAssetPath(AssetPath);
    FString AssetName;
    if (PackageName.Split(TEXT("/"), nullptr, &AssetName, ESearchCase::CaseSensitive, ESearchDir::FromEnd))
    {
        return AssetName;
    }
    return PackageName;
}

UObject* AIStudioLoadAssetObject(const FString& AssetPath)
{
    return StaticLoadObject(UObject::StaticClass(), nullptr, *AssetPath);
}

bool AIStudioSaveAssetPackage(UObject* Asset)
{
    if (!Asset)
    {
        return false;
    }
    UPackage* Package = Asset->GetOutermost();
    if (!Package)
    {
        return false;
    }
    Package->MarkPackageDirty();
    const FString PackageName = Package->GetName();
    FString FileName;
    if (!FPackageName::TryConvertLongPackageNameToFilename(
        PackageName,
        FileName,
        FPackageName::GetAssetPackageExtension()))
    {
        return false;
    }
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = RF_Public | RF_Standalone;
    // The default output device is GError, which can terminate the editor on
    // an ordinary disk/checkout failure. A bridge operation must return a
    // failed save receipt while keeping the user's host alive.
    if (IFileManager::Get().IsReadOnly(*FileName))
    {
        UE_LOG(LogTemp, Warning, TEXT("Tech Connector could not save read-only asset: %s"), *FileName);
        return false;
    }
    SaveArgs.SaveFlags = SAVE_NoError;
    SaveArgs.Error = GWarn;
    return UPackage::SavePackage(Package, Asset, *FileName, SaveArgs);
}

TSharedRef<FJsonObject> AIStudioReflectedPropertyValue(UObject* Object, FProperty* Property)
{
    const TSharedRef<FJsonObject> Row = MakeShared<FJsonObject>();
    Row->SetStringField(TEXT("name"), Property ? Property->GetName() : TEXT(""));
    Row->SetStringField(TEXT("type"), Property ? Property->GetCPPType() : TEXT(""));
    if (!Object || !Property)
    {
        Row->SetStringField(TEXT("value"), TEXT(""));
        return Row;
    }
    const void* ValuePtr = Property->ContainerPtrToValuePtr<void>(Object);
    FString Exported;
    Property->ExportTextItem_Direct(Exported, ValuePtr, nullptr, Object, PPF_None);
    Row->SetStringField(TEXT("value"), Exported);
    return Row;
}

TSharedRef<FJsonObject> AIStudioContainerPropertyValue(
    void* Container,
    UObject* Owner,
    FProperty* Property)
{
    const TSharedRef<FJsonObject> Row = MakeShared<FJsonObject>();
    Row->SetStringField(TEXT("name"), Property ? Property->GetName() : TEXT(""));
    Row->SetStringField(TEXT("type"), Property ? Property->GetCPPType() : TEXT(""));
    if (!Container || !Property)
    {
        Row->SetStringField(TEXT("value"), TEXT(""));
        return Row;
    }
    const void* ValuePtr = Property->ContainerPtrToValuePtr<void>(Container);
    FString Exported;
    Property->ExportTextItem_Direct(Exported, ValuePtr, nullptr, Owner, PPF_None);
    Row->SetStringField(TEXT("value"), Exported);
    return Row;
}

FProperty* AIStudioFindFlexibleProperty(UStruct* Struct, FName RequestedName)
{
    if (!Struct)
    {
        return nullptr;
    }
    if (FProperty* Exact = Struct->FindPropertyByName(RequestedName))
    {
        return Exact;
    }
    FString NormalizedRequest = RequestedName.ToString().ToLower();
    NormalizedRequest.ReplaceInline(TEXT("_"), TEXT(""));
    for (TFieldIterator<FProperty> It(Struct); It; ++It)
    {
        FString Candidate = It->GetName().ToLower();
        Candidate.ReplaceInline(TEXT("_"), TEXT(""));
        if (Candidate == NormalizedRequest)
        {
            return *It;
        }
        if (Candidate.Len() > 1 && Candidate[0] == TCHAR('b') && Candidate.Mid(1) == NormalizedRequest)
        {
            return *It;
        }
    }
    return nullptr;
}

bool AIStudioSetPropertyOnContainerFromJsonValue(
    void* Container,
    UObject* Owner,
    FProperty* Property,
    const FJsonValue* Value,
    FString& OutError)
{
    if (!Container || !Property || !Value)
    {
        OutError = TEXT("Container, property, and JSON value are required.");
        return false;
    }
    void* ValuePtr = Property->ContainerPtrToValuePtr<void>(Container);
    if (FBoolProperty* BoolProperty = CastField<FBoolProperty>(Property))
    {
        BoolProperty->SetPropertyValue(ValuePtr, Value->AsBool());
        return true;
    }
    if (FNumericProperty* NumericProperty = CastField<FNumericProperty>(Property))
    {
        if (NumericProperty->IsInteger())
        {
            NumericProperty->SetIntPropertyValue(ValuePtr, static_cast<int64>(Value->AsNumber()));
        }
        else
        {
            NumericProperty->SetFloatingPointPropertyValue(ValuePtr, Value->AsNumber());
        }
        return true;
    }
    if (FStrProperty* StrProperty = CastField<FStrProperty>(Property))
    {
        StrProperty->SetPropertyValue(ValuePtr, Value->AsString());
        return true;
    }
    if (FNameProperty* NameProperty = CastField<FNameProperty>(Property))
    {
        NameProperty->SetPropertyValue(ValuePtr, FName(*Value->AsString()));
        return true;
    }
    if (FTextProperty* TextProperty = CastField<FTextProperty>(Property))
    {
        TextProperty->SetPropertyValue(ValuePtr, FText::FromString(Value->AsString()));
        return true;
    }
    if (FObjectProperty* ObjectProperty = CastField<FObjectProperty>(Property))
    {
        UObject* LoadedObject = AIStudioLoadAssetObject(Value->AsString());
        if (!LoadedObject)
        {
            OutError = FString::Printf(TEXT("Could not load object value '%s'."), *Value->AsString());
            return false;
        }
        if (!LoadedObject->IsA(ObjectProperty->PropertyClass))
        {
            OutError = FString::Printf(TEXT("Loaded object '%s' is not a %s."), *Value->AsString(), *ObjectProperty->PropertyClass->GetName());
            return false;
        }
        ObjectProperty->SetObjectPropertyValue(ValuePtr, LoadedObject);
        return true;
    }
    FString Imported = Value->Type == EJson::String ? Value->AsString() : TEXT("");
    if (!Imported.IsEmpty() && Property->ImportText_Direct(*Imported, ValuePtr, Owner, PPF_None))
    {
        return true;
    }
    OutError = FString::Printf(TEXT("Unsupported reflected property type '%s'."), *Property->GetCPPType());
    return false;
}

bool AIStudioSetPropertyFromJsonValue(UObject* Object, FProperty* Property, const FJsonValue* Value, FString& OutError)
{
    return AIStudioSetPropertyOnContainerFromJsonValue(Object, Object, Property, Value, OutError);
}

bool AIStudioSetPropertiesFromJson(UObject* Object, const TSharedPtr<FJsonObject>& Properties, TArray<FString>& OutErrors)
{
    if (!Object || !Properties.IsValid())
    {
        return false;
    }
    bool bAnyApplied = false;
    for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Properties->Values)
    {
        FProperty* Property = Object->GetClass()->FindPropertyByName(FName(*Pair.Key));
        if (!Property)
        {
            OutErrors.Add(FString::Printf(TEXT("Property '%s' was not found on %s."), *Pair.Key, *Object->GetClass()->GetName()));
            continue;
        }
        FString Error;
        if (AIStudioSetPropertyFromJsonValue(Object, Property, Pair.Value.Get(), Error))
        {
            bAnyApplied = true;
        }
        else
        {
            OutErrors.Add(Error);
        }
    }
    return bAnyApplied || Properties->Values.Num() == 0;
}

#endif
