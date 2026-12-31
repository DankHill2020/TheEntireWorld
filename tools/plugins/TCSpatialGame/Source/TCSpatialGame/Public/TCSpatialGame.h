#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "GameFramework/Pawn.h"
#include "TCSpatialGame.generated.h"

class UStaticMesh;
class UStaticMeshComponent;

// Decorative level geometry is independent of markers and never triggers gameplay.
UCLASS()
class TCSPATIALGAME_API ATCSpatialSurface : public AActor
{
    GENERATED_BODY()

public:
    ATCSpatialSurface();
    virtual void BeginPlay() override;

    UPROPERTY(VisibleAnywhere, Category="Surface")
    TObjectPtr<UStaticMeshComponent> Visual;

    UPROPERTY(EditAnywhere, Category="Surface")
    FString SurfaceName;

    UPROPERTY(EditAnywhere, Category="Surface")
    FLinearColor SurfaceColor = FLinearColor::White;
};

// All positions are ordinary editable actor transforms. Only rule distances use metres.
UCLASS()
class TCSPATIALGAME_API ATCSpatialMarker : public AActor
{
    GENERATED_BODY()

public:
    ATCSpatialMarker();
    virtual void OnConstruction(const FTransform& Transform) override;
    virtual void BeginPlay() override;

    UPROPERTY(VisibleAnywhere, Category="Marker")
    TObjectPtr<UStaticMeshComponent> Visual;

    UPROPERTY(EditAnywhere, Category="Marker")
    FString MarkerName;

    UPROPERTY(EditAnywhere, Category="Marker")
    FString ShapeName;

    UPROPERTY(EditAnywhere, Category="Marker")
    FString ColorName;

    UPROPERTY(EditAnywhere, Category="Marker", meta=(ClampMin="0.01", Units="m"))
    double ContactRadius = 1.0;

    UPROPERTY(EditAnywhere, Category="Marker")
    FString Activation;

    UPROPERTY(EditAnywhere, Category="Marker")
    FString Effect;

    UPROPERTY(EditAnywhere, Category="Marker")
    int32 Points = 0;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    bool bConsumed = false;

    UFUNCTION(BlueprintCallable, Category="Marker")
    void RefreshAppearance();

    void SetConsumed(bool bValue);

private:
    UPROPERTY()
    TObjectPtr<UStaticMesh> Cube;

    UPROPERTY()
    TObjectPtr<UStaticMesh> Sphere;

    UPROPERTY()
    TObjectPtr<UStaticMesh> Cylinder;
};

UCLASS()
class TCSPATIALGAME_API ATCSpatialPawn : public APawn
{
    GENERATED_BODY()

public:
    ATCSpatialPawn();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void CalcCamera(float DeltaTime, FMinimalViewInfo& OutResult) override;
    FVector FrameCorner() const;

    UPROPERTY(VisibleAnywhere, Category="Arena")
    TObjectPtr<UStaticMeshComponent> Visual;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString GameTitle;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString Objective;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString ArenaPalette;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString ArenaBorder;

    UPROPERTY(EditAnywhere, Category="Arena", meta=(ClampMin="1", Units="m"))
    int32 ArenaWidth = 1;

    UPROPERTY(EditAnywhere, Category="Arena", meta=(ClampMin="1", Units="m"))
    int32 ArenaLength = 1;

    UPROPERTY(EditAnywhere, Category="Arena", meta=(ClampMin="0.01", Units="m/s"))
    double RunSpeed = 1.0;

    UPROPERTY(EditAnywhere, Category="Arena", meta=(ClampMin="0", Units="s"))
    int32 TimeLimit = 0;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString ClockRule;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString RestartButton;

    UPROPERTY(EditAnywhere, Category="Arena")
    int32 ScoreTarget = 0;

    UPROPERTY(EditAnywhere, Category="Arena")
    FString TargetRule;

    UPROPERTY(EditInstanceOnly, Category="Arena")
    TArray<TObjectPtr<ATCSpatialMarker>> Markers;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    int32 Score = 0;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    FString Phase;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    double Remaining = 0;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    int32 RoundNumber = 0;

    UPROPERTY(Transient, VisibleInstanceOnly, Category="Live")
    FString NearbyAction;

    UFUNCTION(BlueprintCallable, Category="Arena")
    bool AssignGameMode();

private:
    FVector StartPosition = FVector::ZeroVector;
    FVector SceneryExtent = FVector::ZeroVector;

    void ResetRound();
    void UpdateContacts(const FVector& From, const FVector& To, bool bInteract);
};

UCLASS()
class TCSPATIALGAME_API ATCSpatialHUD : public AHUD
{
    GENERATED_BODY()

public:
    virtual void DrawHUD() override;
};

UCLASS()
class TCSPATIALGAME_API ATCSpatialGameMode : public AGameModeBase
{
    GENERATED_BODY()

public:
    ATCSpatialGameMode();
};
