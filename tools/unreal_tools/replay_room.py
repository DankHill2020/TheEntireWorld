"""Build a self-contained test room for a two-occupant replay gate."""
import json
import re

from unreal_tools import level


def create_replay_room(map_path, player_blueprint, echo_mesh, echo_material,
                       plate_a_tag, plate_b_tag, echo_tag, exit_tag, plate_distance=480.0):
    import unreal

    paths=(map_path, player_blueprint, echo_mesh, echo_material)
    if not all(re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)+[A-Za-z0-9_]+",p) for p in paths):
        raise ValueError("Supply exact project package paths.")
    if len(set((plate_a_tag,plate_b_tag,echo_tag,exit_tag)))!=4 or not all((plate_a_tag,plate_b_tag,echo_tag,exit_tag)):
        raise ValueError("The four actor tags must be distinct and nonempty.")
    if not 300<=plate_distance<=1200:raise ValueError("Choose a plate distance between 300 and 1200 cm.")
    lib=unreal.EditorAssetLibrary
    if lib.does_asset_exist(map_path):raise ValueError("Choose a new map path. The requested map already exists.")
    if unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages():
        raise RuntimeError("Save the current level before switching to a new room.")
    char=lib.load_blueprint_class(player_blueprint)
    mesh=lib.load_asset(echo_mesh)
    material=lib.load_asset(echo_material)
    anim=unreal.get_default_object(char).get_editor_property("mesh").get_editor_property("anim_class")
    if not isinstance(mesh,unreal.SkeletalMesh) or not isinstance(material,unreal.MaterialInterface) or not anim:
        raise ValueError("The room needs a skinned echo mesh, a material and a character with a compiled AnimInstance.")
    distance=float(plate_distance)
    gate_x=distance+60
    block=[]
    def box(label,xyz,scale):
        block.append(dict(label=label,class_path="/Script/Engine.StaticMeshActor",mesh_path="/Engine/BasicShapes/Cube.Cube",
                          location=list(xyz),scale=list(scale)))
    box("Room Floor",(0,0,-10),((2*gate_x+400)/100,8,.2))
    for side in (-1,1):box("Side Wall "+str(side),(0,side*392,110),((2*gate_x+400)/100,.16,2.2))
    box("West Wall",(-gate_x-130,0,110),(.18,8,2.2))
    for side in (-1,1):box("Exit Wall "+str(side),(gate_x,side*240,110),(.18,3.2,2.2))
    box("Plate A",(-distance,0,2),(2.1,2.1,.04))
    box("Plate B",(distance,0,2),(2.1,2.1,.04))
    box("Exit",(gate_x,0,105),(.18,1.6,2.1))
    receipt=json.loads(level.create_validation_map(map_path,block,save=False,create_only=True))
    if not receipt.get("ok") or receipt.get("warnings"):raise RuntimeError(str(receipt))
    editor=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors={str(a.get_actor_label()):a for a in editor.get_all_level_actors()}
    for label,tag in (("Plate A",plate_a_tag),("Plate B",plate_b_tag),("Exit",exit_tag)):
        actors[label].set_editor_property("tags",[tag])
    def spawn(cls,xyz,label,rot=None):
        actor=editor.spawn_actor_from_class(cls,unreal.Vector(*xyz),rot or unreal.Rotator())
        if not actor:raise RuntimeError("Could not place "+label)
        actor.set_actor_label(label)
        return actor
    ghost=spawn(unreal.SkeletalMeshActor,(0,0,90),"Afterimage")
    ghost.set_editor_property("tags",[echo_tag])
    visual=ghost.skeletal_mesh_component
    visual.set_mobility(unreal.ComponentMobility.MOVABLE)
    visual.set_skeletal_mesh_asset(mesh)
    visual.set_anim_instance_class(anim)
    for i in range(visual.get_num_materials()):visual.set_material(i,material)
    ghost.set_actor_enable_collision(False)
    ghost.set_actor_hidden_in_game(True)
    sun=spawn(unreal.DirectionalLight,(0,100,500),"Daylight",unreal.Rotator(0,-55,25))
    sun.light_component.set_intensity(3.0)
    for label,x,color in (("Anchor plate light",-distance,(60,170,255)),("Exit plate light",distance,(255,185,55))):
        light=spawn(unreal.PointLight,(x,0,160),label).point_light_component
        light.set_light_color(unreal.LinearColor(*(v/255 for v in color),1.0))
        light.set_intensity(3500)
    def sign(label, caption, xyz, yaw, size):
        actor=spawn(unreal.TextRenderActor,xyz,label,unreal.Rotator(0,0,yaw))
        text=actor.get_component_by_class(unreal.TextRenderComponent)
        text.set_text(caption)
        text.set_world_size(size)
        text.set_horizontal_alignment(unreal.HorizTextAligment.EHTA_CENTER)
    sign("Recording plate sign","A  /  ECHO",(-distance,0,165),0,28)
    sign("Exit plate sign","B  /  PLAYER",(distance,0,165),180,28)
    sign("Controls","1  Equip rewind     Q  Mark     E  Rewind     R  Restart",(0,-365,205),90,19)
    spawn(unreal.PlayerStart,(0,240,100),"Fallback Player Start")
    pawn=level.place_player_pawn(map_path,player_blueprint,"LesterPhoenix - Player",[0,0,96])
    if not pawn.get("ok"):raise RuntimeError(str(pawn))
    return {"ok":True,"map_path":map_path,"player":pawn["actor_path"],"echo_mesh":mesh.get_path_name(),
            "plate_distance":distance,"exit_x":gate_x,"saved":True}

