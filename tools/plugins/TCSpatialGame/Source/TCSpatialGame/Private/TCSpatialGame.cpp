#include "TCSpatialGame.h"

#include "Camera/CameraTypes.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/WorldSettings.h"
#include "InputCoreTypes.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Modules/ModuleManager.h"
#include "UObject/ConstructorHelpers.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, TCSpatialGame)

namespace
{
    constexpr double UnitsPerMetre = 100.0;
    const FLinearColor Aqua(0.03f, 0.82f, 0.96f);
    constexpr float HudHeaderHeight = 84.f;
    constexpr float HudFooterHeight = 50.f;

    float InterfaceScale(float Width, float Height)
    {
        return FMath::Clamp(FMath::Min(Width / 1050.f, Height / 720.f), 0.55f, 3.f);
    }

    FLinearColor MarkerColor(const FString& Name)
    {
        if (Name == TEXT("gold")) return FLinearColor(1.f, 0.59f, 0.02f);
        if (Name == TEXT("cyan")) return Aqua;
        if (Name == TEXT("red")) return FLinearColor(0.96f, 0.035f, 0.06f);
        if (Name == TEXT("green")) return FLinearColor(0.08f, 0.84f, 0.27f);
        if (Name == TEXT("purple")) return FLinearColor(0.62f, 0.12f, 1.f);
        return FLinearColor::White;
    }

    FString InteractionPrompt(const ATCSpatialMarker& Marker)
    {
        if (Marker.Effect == TEXT("score"))
            return FString::Printf(TEXT("Press E to collect +%d"), Marker.Points);
        if (Marker.Effect == TEXT("exit")) return TEXT("Exit open    Press E to exit");
        if (Marker.Effect == TEXT("win")) return TEXT("Press E to finish");
        if (Marker.Effect == TEXT("lose")) return TEXT("Danger    Pressing E ends your run");
        return {};
    }

    // Earliest point on the movement segment inside the target's circle.
    TOptional<double> FirstTouch(const FVector2D& ToCenter, const FVector2D& Travel, double RadiusSquared)
    {
        const double Outside = ToCenter.SizeSquared() - RadiusSquared;
        if (Outside <= 0.0) return 0.0;
        const double Forward = FVector2D::DotProduct(Travel, ToCenter);
        if (Forward <= 0.0) return {};
        const double Disc = Forward * Forward - Travel.SizeSquared() * Outside;
        if (Disc < 0.0) return {};
        const double Entry = Outside / (Forward + FMath::Sqrt(Disc));
        if (Entry > 1.0) return {};
        return Entry;
    }

    void Tint(UStaticMeshComponent* Mesh, const FLinearColor& Color)
    {
        if (UMaterialInstanceDynamic* Material = Mesh->CreateDynamicMaterialInstance(0))
        {
            Material->SetVectorParameterValue(TEXT("Color"), Color);
        }
    }

    void PlaceAtFloor(UStaticMeshComponent* Component, AActor* Owner)
    {
        Owner->SetRootComponent(Component);
        Component->SetMobility(EComponentMobility::Movable);
        Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Component->SetGenerateOverlapEvents(false);
    }
}

ATCSpatialSurface::ATCSpatialSurface()
{
    Visual = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("SurfaceMesh"));
    PlaceAtFloor(Visual, this);
    static ConstructorHelpers::FObjectFinder<UStaticMesh> Cube(TEXT("/Engine/BasicShapes/Cube.Cube"));
    Visual->SetStaticMesh(Cube.Object);
    Visual->SetCastShadow(false);
}

void ATCSpatialSurface::BeginPlay()
{
    Super::BeginPlay();
    Tint(Visual, SurfaceColor);
}

ATCSpatialMarker::ATCSpatialMarker()
{
    Visual = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("MarkerMesh"));
    PlaceAtFloor(Visual, this);
    static ConstructorHelpers::FObjectFinder<UStaticMesh> CubeAsset(TEXT("/Engine/BasicShapes/Cube.Cube"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> SphereAsset(TEXT("/Engine/BasicShapes/Sphere.Sphere"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> CylinderAsset(TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
    Cube = CubeAsset.Object;
    Sphere = SphereAsset.Object;
    Cylinder = CylinderAsset.Object;
}

void ATCSpatialMarker::RefreshAppearance()
{
    Visual->SetStaticMesh(ShapeName == TEXT("sphere") ? Sphere.Get() :
                         ShapeName == TEXT("cylinder") ? Cylinder.Get() : Cube.Get());
}

void ATCSpatialMarker::OnConstruction(const FTransform& Transform)
{
    Super::OnConstruction(Transform);
    RefreshAppearance();
}

void ATCSpatialMarker::BeginPlay()
{
    Super::BeginPlay();
    RefreshAppearance();
    Tint(Visual, MarkerColor(ColorName));
}

void ATCSpatialMarker::SetConsumed(bool bValue)
{
    bConsumed = bValue;
    SetActorHiddenInGame(bValue);
}

ATCSpatialPawn::ATCSpatialPawn()
{
    PrimaryActorTick.bCanEverTick = true;
    PrimaryActorTick.TickGroup = TG_PostPhysics;
    AutoPossessPlayer = EAutoReceiveInput::Player0;
    Visual = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("PlayerMesh"));
    PlaceAtFloor(Visual, this);
    static ConstructorHelpers::FObjectFinder<UStaticMesh> Asset(TEXT("/Engine/BasicShapes/Sphere.Sphere"));
    Visual->SetStaticMesh(Asset.Object);
}

bool ATCSpatialPawn::AssignGameMode()
{
    UWorld* World = GetWorld();
    if (!World || World->IsGameWorld()) return false;
    AWorldSettings* Settings = World->GetWorldSettings();
    if (!IsValid(Settings)) return false;
    Settings->Modify();
    Settings->DefaultGameMode = ATCSpatialGameMode::StaticClass();
    return true;
}

void ATCSpatialPawn::BeginPlay()
{
    Super::BeginPlay();
    StartPosition = GetActorLocation();
    // Frame authored scenery once without expanding the playable boundaries.
    for (TActorIterator<ATCSpatialSurface> Surface(GetWorld()); Surface; ++Surface)
    {
        FVector Center, Extent;
        Surface->GetActorBounds(false, Center, Extent);
        SceneryExtent = SceneryExtent.ComponentMax(Center.GetAbs() + Extent);
    }
    Tint(Visual, FLinearColor(0.07f, 0.32f, 1.f));
    ResetRound();
}

FVector ATCSpatialPawn::FrameCorner() const
{
    return FVector(FMath::Max(ArenaLength * UnitsPerMetre / 2, SceneryExtent.X),
                  -FMath::Max(ArenaWidth * UnitsPerMetre / 2, SceneryExtent.Y), SceneryExtent.Z);
}

void ATCSpatialPawn::ResetRound()
{
    ++RoundNumber;
    Phase = TEXT("running");
    Score = 0;
    Remaining = TimeLimit;
    NearbyAction.Reset();
    SetActorLocation(StartPosition);
    for (ATCSpatialMarker* Marker : Markers)
    {
        if (IsValid(Marker)) Marker->SetConsumed(false);
    }
}

void ATCSpatialPawn::CalcCamera(float DeltaTime, FMinimalViewInfo& OutResult)
{
    // Look along -Z. Positive Unreal X points up the screen and +Y points right.
    int32 Width = 0, Height = 0;
    if (const APlayerController* Player = Cast<APlayerController>(GetController()))
    {
        Player->GetViewportSize(Width, Height);
    }
    if (Width <= 0 || Height <= 0)
    {
        Width = 1280;
        Height = 720;
    }
    // Fit the floor into the free rectangle between HUD bars, including space
    // for labels around its perimeter, regardless of the window's aspect ratio.
    const double Scale = InterfaceScale(Width, Height);
    const double AvailableWidth = FMath::Max(Width * 0.5, Width - Scale * 96.0);
    const double AvailableHeight = FMath::Max(Height * 0.5, Height - Scale * (HudHeaderHeight + HudFooterHeight + 72.0));
    const FVector Corner = FrameCorner();
    const double UnitsPerPixel = 2.0 * FMath::Max(-Corner.Y / AvailableWidth, Corner.X / AvailableHeight);
    OutResult.ProjectionMode = ECameraProjectionMode::Perspective;
    OutResult.FOV = 58.0f;
    OutResult.AspectRatioAxisConstraint = AspectRatio_MaintainXFOV;
    OutResult.bConstrainAspectRatio = false;
    OutResult.Location = FVector((HudHeaderHeight - HudFooterHeight) * 0.5 * Scale * UnitsPerPixel, 0.0,
                                 Corner.Z + Width * UnitsPerPixel * 0.5 / FMath::Tan(FMath::DegreesToRadians(OutResult.FOV * 0.5)));
    OutResult.Rotation = FRotator(-90.0, 0.0, 0.0);
}

void ATCSpatialPawn::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    APlayerController* Player = Cast<APlayerController>(GetController());
    if (!Player || !Player->IsLocalController()) return;
    if (Phase != TEXT("running"))
    {
        const FKey Key = RestartButton == TEXT("Space") ? EKeys::SpaceBar :
                         RestartButton == TEXT("E") ? EKeys::E : EKeys::R;
        if (Player->WasInputKeyJustPressed(Key)) ResetRound();
        return;
    }
    const FVector Direction(
        int32(Player->IsInputKeyDown(EKeys::W)) - int32(Player->IsInputKeyDown(EKeys::S)),
        int32(Player->IsInputKeyDown(EKeys::D)) - int32(Player->IsInputKeyDown(EKeys::A)), 0.0);
    const FVector From = GetActorLocation();
    FVector To = From + Direction.GetSafeNormal() * (RunSpeed * UnitsPerMetre * DeltaSeconds);
    const double HalfLength = 0.5 * UnitsPerMetre * ArenaLength;
    const double HalfWidth = 0.5 * UnitsPerMetre * ArenaWidth;
    To.X = FMath::Clamp(To.X, -HalfLength, HalfLength);
    To.Y = FMath::Clamp(To.Y, -HalfWidth, HalfWidth);
    SetActorLocation(To);
    UpdateContacts(From, To, Player->WasInputKeyJustPressed(EKeys::E));

    if (TimeLimit > 0)
    {
        Remaining = FMath::Max(0.0, Remaining - DeltaSeconds);
        if (Remaining <= 0 && Phase == TEXT("running"))
        {
            if (ClockRule == TEXT("win")) Phase = TEXT("won");
            if (ClockRule == TEXT("lose")) Phase = TEXT("lost");
        }
    }
}

void ATCSpatialPawn::UpdateContacts(const FVector& From, const FVector& To, bool bInteract)
{
    struct FContact
    {
        ATCSpatialMarker* Marker;
        double Fraction;
        bool bInside;
    };
    TArray<FContact, TInlineAllocator<24>> Contacts;
    const FVector2D Travel(To - From);
    NearbyAction.Reset();
    for (ATCSpatialMarker* Marker : Markers)
    {
        if (!IsValid(Marker) || Marker->bConsumed || Marker->Activation == TEXT("none")) continue;
        const FVector Point = Marker->GetActorLocation();
        const double RadiusSquared = FMath::Square(Marker->ContactRadius * UnitsPerMetre);
        const bool bInside = FVector::DistSquared2D(Point, To) <= RadiusSquared;
        if (Marker->Activation == TEXT("touch"))
        {
            const TOptional<double> Entry = FirstTouch(FVector2D(Point - From), Travel, RadiusSquared);
            if (Entry.IsSet()) Contacts.Add({Marker, Entry.GetValue(), bInside});
        }
        else if (bInside && Marker->Activation == TEXT("interact"))
        {
            // E is an instantaneous input at the player's final position, never a sweep.
            Contacts.Add({Marker, 1.0, true});
        }
    }
    Contacts.StableSort([](const FContact& A, const FContact& B) { return A.Fraction < B.Fraction; });
    for (const FContact& Contact : Contacts)
    {
        ATCSpatialMarker* Marker = Contact.Marker;
        // Eligibility stays visible throughout contact, including between key presses.
        if (Marker->Effect == TEXT("exit") && Score < ScoreTarget)
        {
            if (!Contact.bInside) continue;
            const int32 Missing = ScoreTarget - Score;
            NearbyAction = FString::Printf(TEXT("Exit locked    Need %d more %s"), Missing,
                Missing == 1 ? TEXT("point") : TEXT("points"));
            continue;
        }
        if (Marker->Activation == TEXT("interact") && !bInteract)
        {
            NearbyAction = InteractionPrompt(*Marker);
            continue;
        }
        if (Marker->Effect == TEXT("score"))
        {
            Marker->SetConsumed(true);
            Score += Marker->Points;
            if (TargetRule == TEXT("win") && Score >= ScoreTarget) Phase = TEXT("won");
        }
        else if (Marker->Effect == TEXT("win") || Marker->Effect == TEXT("exit")) Phase = TEXT("won");
        else if (Marker->Effect == TEXT("lose")) Phase = TEXT("lost");
        if (Phase != TEXT("running"))
        {
            if (!Contact.bInside) SetActorLocation(FMath::Lerp(From, To, Contact.Fraction));
            break;
        }
    }
}

ATCSpatialGameMode::ATCSpatialGameMode()
{
    DefaultPawnClass = nullptr;  // The player is the map's editable auto-possessed pawn.
    HUDClass = ATCSpatialHUD::StaticClass();
}

void ATCSpatialHUD::DrawHUD()
{
    Super::DrawHUD();
    const ATCSpatialPawn* Pawn = Cast<ATCSpatialPawn>(GetOwningPawn());
    if (!Canvas || !Pawn) return;
    const float Width = Canvas->SizeX;
    const float Height = Canvas->SizeY;
    if (Width < 100 || Height < 120) return;
    const float Scale = InterfaceScale(Width, Height);
    const float Top = HudHeaderHeight * Scale, Bottom = Height - HudFooterHeight * Scale;
    const FLinearColor Panel(0.010f, 0.022f, 0.045f);
    const FLinearColor Subtle(0.58f, 0.71f, 0.84f);
    const FLinearColor Line(0.045f, 0.102f, 0.16f);
    const FLinearColor Warning(1.f, 0.18f, 0.09f);
    UFont* Font = GEngine->GetLargeFont();
    // Align by the measured font height instead of assuming the project's font metrics.
    const auto Label = [&](const FString& Text, float X, float Y, float MaxWidth, float Size,
                           FLinearColor Color, bool bCentered = false)
    {
        float W, H;
        GetTextSize(Text, W, H, Font, 1.f);
        if (W <= 0 || H <= 0 || MaxWidth <= 0) return;
        const float Zoom = FMath::Min(Size * Scale / H, MaxWidth / W);
        DrawText(Text, Color, X - (bCentered ? W * Zoom * 0.5f : 0.f), Y - H * Zoom * 0.5f, Font, Zoom);
    };

    // Frame the projected floor without covering the player at the movement limits.
    const FVector Corner = Project(Pawn->FrameCorner());
    const float Side = FMath::Max(0.f, float(Corner.X) - 12.f * Scale);
    const float Edge = FMath::Max(0.f, float(Corner.Y) - Top - 12.f * Scale);
    const FLinearColor Surround(0.004f, 0.010f, 0.021f);
    DrawRect(Surround, 0, Top, Side, Bottom - Top);
    DrawRect(Surround, Width - Side, Top, Side, Bottom - Top);
    DrawRect(Surround, Side, Top, Width - 2 * Side, Edge);
    DrawRect(Surround, Side, Bottom - Edge, Width - 2 * Side, Edge);
    DrawRect(Panel, 0, 0, Width, Top);
    DrawRect(Line, 0, Top - 1, Width, 1);
    const float Margin = 24.f * Scale;
    const int32 StatCount = 1 + (Pawn->ScoreTarget > 0) + (Pawn->TimeLimit > 0);
    const float Slot = FMath::Min(126.f * Scale, Width * 0.48f / StatCount);
    const float Stats = Width - Margin - Slot * StatCount;
    DrawRect(Aqua, Margin, 18 * Scale, 3 * Scale, 48 * Scale);
    const float Left = Margin + 15 * Scale;
    Label(Pawn->GameTitle, Left, 29 * Scale, Stats - Left - 8 * Scale, 28, FLinearColor::White);
    Label(Pawn->Objective, Left, 57 * Scale, Stats - Left - 8 * Scale, 19, Subtle);
    const auto Stat = [&](float X, const TCHAR* Name, const FString& Value, FLinearColor Color)
    {
        DrawRect(Line, X, 17 * Scale, 1, 50 * Scale);
        Label(Name, X + Slot / 2, 25 * Scale, Slot * 0.9f, 14, Subtle, true);
        Label(Value, X + Slot / 2, 53 * Scale, Slot * 0.9f, 27, Color, true);
    };
    // The target is a threshold. Optional pickups can take the score above it.
    Stat(Stats, TEXT("SCORE"), FString::FromInt(Pawn->Score), Aqua);
    if (Pawn->ScoreTarget > 0)
        Stat(Stats + Slot, TEXT("TARGET"), FString::FromInt(Pawn->ScoreTarget),
             Pawn->Score >= Pawn->ScoreTarget ? Aqua : FLinearColor::White);
    if (Pawn->TimeLimit > 0)
    {
        // Reserve 0.0s for the frame the round actually expires.
        const double DisplaySeconds = FMath::CeilToDouble(Pawn->Remaining * 10.0) / 10.0;
        Stat(Width - Margin - Slot, TEXT("TIME LEFT"), FString::Printf(TEXT("%.1fs"), DisplaySeconds),
             Pawn->Remaining <= 5 ? Warning : FLinearColor::White);
        DrawRect(Aqua, 0, Top - 2 * Scale, Width * FMath::Clamp(Pawn->Remaining / Pawn->TimeLimit, 0.0, 1.0), 2 * Scale);
    }

    const auto Tag = [&](const AActor* Actor, const FString& Text, const FLinearColor& Accent, bool bAbove)
    {
        const FVector Location = Actor->GetActorLocation();
        const FVector P = Project(Location);
        const float Radius = FMath::Abs(float(Project(Location + FVector(0, Location.Z, 0)).X - P.X));
        float W, H;
        GetTextSize(Text, W, H, Font, 1.f);
        const float Half = FMath::Min(Width * 0.45f, (10.f + W * 8.f / FMath::Max(1.f, H)) * Scale);
        const float X = FMath::Clamp(float(P.X), Half, Width - Half);
        const float Offset = Radius + 19.f * Scale;
        const float Y = FMath::Clamp(float(P.Y) + (bAbove ? -Offset : Offset), Top + 14 * Scale, Bottom - 14 * Scale);
        DrawRect(Panel, X - Half, Y - 12 * Scale, Half * 2, 24 * Scale);
        DrawRect(Accent, X - Half, Y - 12 * Scale, 3 * Scale, 24 * Scale);
        Label(Text, X, Y, 2 * Half - 8 * Scale, 16, FLinearColor::White, true);
    };
    bool bInteract = false;
    const TCHAR* GoalHelp = nullptr;
    for (const ATCSpatialMarker* Marker : Pawn->Markers)
    {
        if (!IsValid(Marker) || Marker->bConsumed || Marker->Activation == TEXT("none")) continue;
        FString MarkerLabel;
        if (Marker->Effect == TEXT("score")) MarkerLabel = FString::Printf(TEXT("+%d"), Marker->Points);
        else if (Marker->Effect == TEXT("exit"))
        {
            const bool bReady = Pawn->Score >= Pawn->ScoreTarget;
            MarkerLabel = bReady ? TEXT("Exit open") : TEXT("Exit locked");
            if (bReady)
                GoalHelp = Marker->Activation == TEXT("interact") ? TEXT("Goal met. Reach the exit and press E")
                                                                  : TEXT("Goal met. Reach the exit");
        }
        else if (Marker->Effect == TEXT("win")) MarkerLabel = TEXT("Goal");
        else if (Marker->Effect == TEXT("lose")) MarkerLabel = TEXT("Danger");
        else continue;
        if (Marker->Activation == TEXT("interact") &&
            (Marker->Effect != TEXT("exit") || Pawn->Score >= Pawn->ScoreTarget))
        {
            bInteract = true;
            MarkerLabel = TEXT("[E] ") + MarkerLabel;
        }
        Tag(Marker, MarkerLabel, MarkerColor(Marker->ColorName), false);
    }
    Tag(Pawn, TEXT("You"), Aqua, true);

    DrawRect(Panel, 0, Bottom, Width, Height - Bottom);
    DrawRect(Line, 0, Bottom, Width, 1);
    const float CenterX = Width * 0.5f;
    const float CenterY = (Top + Bottom) * 0.5f;
    if (Pawn->Phase == TEXT("running"))
    {
        FString Help = TEXT("W A S D    Move");
        if (!Pawn->NearbyAction.IsEmpty()) Help += TEXT("       ") + Pawn->NearbyAction;
        else if (GoalHelp) Help += FString(TEXT("       ")) + GoalHelp;
        else if (bInteract) Help += TEXT("       E    Interact");
        Label(Help, CenterX, (Bottom + Height) / 2, Width - 2 * Margin, 19, FLinearColor::White, true);
    }
    else
    {
        const bool bWon = Pawn->Phase == TEXT("won");
        const FLinearColor Accent = bWon ? Aqua : Warning;
        const float Half = FMath::Min(Width * 0.45f, 190.f * Scale);
        DrawRect(FLinearColor(0, 0, 0, 0.45f), 0, Top, Width, Bottom - Top);
        DrawRect(Panel, CenterX - Half, CenterY - 58 * Scale, Half * 2, 116 * Scale);
        DrawRect(Accent, CenterX - Half, CenterY - 58 * Scale, Half * 2, 3 * Scale);
        Label(bWon ? TEXT("Victory") : TEXT("Round lost"), CenterX, CenterY - 14 * Scale, Half * 1.8f, 34, Accent, true);
        Label(TEXT("Press ") + Pawn->RestartButton + TEXT(" to restart"), CenterX, CenterY + 22 * Scale,
              Half * 1.8f, 20, FLinearColor::White, true);
    }
}
