#pragma once

// Shared private helpers; host behavior remains in the original domain implementations.
#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
class FProperty;

FString AIStudioJsonString(const TSharedRef<FJsonObject>& Object);

TSharedPtr<FJsonObject> AIStudioParseJsonObject(const FString& JsonText);

TSharedPtr<FJsonValue> AIStudioParseJsonValueOrString(const FString& JsonText);

void AIStudioSetJsonValueField(const TSharedRef<FJsonObject>& Object, const FString& FieldName, const FJsonValue* Value);

FString AIStudioPackageNameFromAssetPath(const FString& AssetPath);

FString AIStudioAssetNameFromAssetPath(const FString& AssetPath);

UObject* AIStudioLoadAssetObject(const FString& AssetPath);

bool AIStudioSaveAssetPackage(UObject* Asset);

TSharedRef<FJsonObject> AIStudioReflectedPropertyValue(UObject* Object, FProperty* Property);

TSharedRef<FJsonObject> AIStudioContainerPropertyValue(
    void* Container,
    UObject* Owner,
    FProperty* Property);

FProperty* AIStudioFindFlexibleProperty(UStruct* Struct, FName RequestedName);

bool AIStudioSetPropertyOnContainerFromJsonValue(
    void* Container,
    UObject* Owner,
    FProperty* Property,
    const FJsonValue* Value,
    FString& OutError);

bool AIStudioSetPropertyFromJsonValue(UObject* Object, FProperty* Property, const FJsonValue* Value, FString& OutError);

bool AIStudioSetPropertiesFromJson(UObject* Object, const TSharedPtr<FJsonObject>& Properties, TArray<FString>& OutErrors);
