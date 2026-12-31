"""Build editable K2 graphs for recording playback and simultaneous pressure switches."""
from __future__ import annotations

import json
import re

from unreal_tools import blueprint as bp

ACTOR = "object:/Script/Engine.Actor"


class Graph:
    """Construct one graph spec. Every connection is checked by Unreal's graph schema."""
    def __init__(self, unreal, asset):
        self.nodes, self.links, self.variables = [], [], []
        self.events = {}
        editor = bp._graph_editor(unreal, asset, "EventGraph")
        for name in ("ReceiveBeginPlay","ReceiveTick"):
            node = editor.find_event_node(name)
            if node:
                self.events[name] = node.get_name()

    def node(self, **spec):
        i = len(self.nodes)
        key = "tc_" + str(i)
        self.nodes.append(dict(id=key, x=(i % 10)*360, y=(i//10)*210, **spec))
        return key

    def link(self, src, dst, pin):
        self.links.append(dict(source_node=src[0], source_pin=src[1], target_node=dst, target_pin=pin))

    def inputs(self, node, inputs):
        values = {}
        for pin, value in inputs.items():
            if isinstance(value, tuple):
                self.link(value,node,pin)
            else:
                values[pin]=str(value)
        if values:self.nodes[-1]["pin_values"]=values

    def call(self, fn, /, **inputs):
        node=self.node(function_path="/Script/Engine."+fn)
        self.inputs(node,inputs)
        return node

    def expr(self, fn, /, **inputs):
        return self.call(fn,**inputs),"ReturnValue"

    def event(self,name):
        if name not in self.events:
            raise ValueError("The component template must expose "+name)
        return self.node(existing_node=self.events[name]),"then"

    def var(self,name,kind,default=None,array=False):
        value=dict(name=name,type=kind,is_array=array)
        if default is not None:value["default_value"]=default
        self.variables.append(value)

    def get(self,name,owner=None,cls=None):
        spec={"variable_get":name}
        if cls:spec["variable_owner_class"]=cls
        n=self.node(**spec)
        if owner:self.link(owner,n,"self")
        return n,name

    def set(self,exec_pin,name,value):
        n=self.node(variable_set=name)
        self.inputs(n,{name:value,"execute":exec_pin})
        return n,"then"

    def run(self,exec_pin,fn,/,**inputs):
        return self.call(fn,execute=exec_pin,**inputs),"then"

    def branch(self,src,condition):
        n=self.node(palette_action="Utilities|FlowControl|Branch")
        self.link(src,n,"execute")
        self.link(condition,n,"Condition")
        return (n,"then"),(n,"else")

    def at(self,items,index):
        n=self.node(palette_action="Utilities|Array|Get(acopy)")
        self.inputs(n,{"Array":items,"Dimension 1":index})
        return n,"Output"

    def tagged(self,src,tag,member):
        n=self.call("GameplayStatics:GetAllActorsWithTag",execute=src,Tag=tag)
        items=(n,"OutActors")
        size=self.expr("KismetArrayLibrary:Array_Length",TargetArray=items)
        yes,_=self.branch((n,"then"),self.expr("KismetMathLibrary:EqualEqual_IntInt",A=size,B=1))
        return self.set(yes,member,self.at(items,0))

    def serialize(self):
        return dict(nodes=self.nodes,links=self.links,variables=self.variables)


def _safe_package(path):
    if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)+[A-Za-z0-9_]+",path):
        raise ValueError("Supply an exact Unreal package path")
    return path


def _component(unreal,path):
    _safe_package(path)
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        bp.create_from_template("actor",path,"/Script/Engine.ActorComponent",save=False)
    asset=bp._load_blueprint(unreal,path)
    if unreal.BlueprintEditorLibrary.get_blueprint_parent_class(asset)!=unreal.ActorComponent.static_class():
        raise ValueError("The destination is not a Blueprint actor component")
    return asset


def _key(g, key):
    if not re.fullmatch(r"[A-Za-z0-9_]+",key):raise ValueError("Invalid input key")
    pc=g.expr("GameplayStatics:GetPlayerController",PlayerIndex=0)
    return g.expr("PlayerController:WasInputKeyJustPressed",self=pc,Key=key)


def author_path_echo(asset_path, recorder_path, echo_tag, hold_seconds=8.0, anchor_key="Q", save=False):
    """Replay recorded transforms on a tagged movable actor after the owner's rewind ends."""
    import unreal
    if not echo_tag or not 0.1<=float(hold_seconds)<=120:raise ValueError("Choose a tag and a hold duration from 0.1 to 120 seconds")
    recorder=bp._load_blueprint(unreal,_safe_package(recorder_path))
    cls=recorder.generated_class().get_path_name()
    members={str(v).split(".")[-1] for v in unreal.BlueprintEditorLibrary.list_member_variable_names(recorder)}
    expected={"RecordedLocations","RecordedRotations","PoseHistory","AnchorIndex","bIsRewinding"}
    if not expected<=members:raise ValueError("Recorder is missing "+str(expected-members))
    asset=_component(unreal,asset_path)
    g=Graph(unreal,asset)
    for name,kind in (("EchoActor",ACTOR),("Armed","bool"),("DuringRewind","bool"),("Replaying","bool"),("EchoReady","bool"),
                      ("AnchorTime","double"),("Duration","double"),("PlaybackTime","double"),("First","int"),("Last","int")):
        g.var(name,kind)
    g.var("Trail","vector",array=True)
    g.var("Facing","rotator",array=True)
    g.var("EchoPoses","/Script/Engine.PoseSnapshot",array=True)
    begin=g.tagged(g.event("ReceiveBeginPlay"),echo_tag,"EchoActor")
    ghost=g.get("EchoActor")
    def hide(src,hidden):return g.run(src,"Actor:SetActorHiddenInGame",self=ghost,bNewHidden=str(hidden).lower())
    begin=hide(begin,True)
    owner=g.expr("ActorComponent:GetOwner")
    rec=g.expr("Actor:GetComponentByClass",self=owner,ComponentClass=cls)
    valid=g.expr("KismetSystemLibrary:IsValid",Object=rec)
    ready,_=g.branch(begin,valid)
    g.set(ready,"EchoReady","true")
    tick,_=g.branch(g.event("ReceiveTick"),g.get("EchoReady"))
    anchor,normal=g.branch(tick,_key(g,anchor_key))
    now=g.expr("GameplayStatics:GetTimeSeconds")
    anchor=hide(anchor,True)
    for k,v in (("Armed","true"),("AnchorTime",now),("Replaying","false"),("DuringRewind","false")):anchor=g.set(anchor,k,v)
    armed,idle=g.branch(normal,g.get("Armed"))
    current=lambda name:g.get(name,rec,cls)
    active,finished=g.branch(armed,current("bIsRewinding"))
    _,start=g.branch(active,g.get("DuringRewind"))
    sub=lambda a,b:g.expr("KismetMathLibrary:Subtract_DoubleDouble",A=a,B=b)
    start=g.set(start,"Trail",current("RecordedLocations"))
    start=g.set(start,"Facing",current("RecordedRotations"))
    start=g.set(start,"EchoPoses",current("PoseHistory"))
    length=g.expr("KismetArrayLibrary:Array_Length",TargetArray=g.get("Trail"))
    start=g.set(start,"Last",g.expr("KismetMathLibrary:Subtract_IntInt",A=length,B=1))
    start=g.set(start,"First",g.expr("KismetMathLibrary:Clamp",Value=current("AnchorIndex"),Min=0,Max=g.get("Last")))
    start=g.set(start,"Duration",g.expr("KismetMathLibrary:FMax",A=sub(now,g.get("AnchorTime")),B=.01))
    g.set(start,"DuringRewind","true")
    end,_=g.branch(finished,g.get("DuringRewind"))
    end=g.set(end,"Armed","false")
    end=g.set(end,"DuringRewind","false")
    end,_=g.branch(end,g.expr("KismetMathLibrary:Greater_IntInt",A=g.get("Last"),B=g.get("First")))
    end=g.set(end,"PlaybackTime",now)
    end=hide(end,False)
    g.set(end,"Replaying","true")
    play,_=g.branch(idle,g.get("Replaying"))
    elapsed=sub(now,g.get("PlaybackTime"))
    expired,show=g.branch(play,g.expr("KismetMathLibrary:Greater_DoubleDouble",A=elapsed,
                          B=g.expr("KismetMathLibrary:Add_DoubleDouble",A=g.get("Duration"),B=hold_seconds)))
    g.set(hide(expired,True),"Replaying","false")
    portion=g.expr("KismetMathLibrary:FClamp",Value=g.expr("KismetMathLibrary:Divide_DoubleDouble",A=elapsed,B=g.get("Duration")),Min=0,Max=1)
    count=g.expr("KismetMathLibrary:Subtract_IntInt",A=g.get("Last"),B=g.get("First"))
    offset=g.expr("KismetMathLibrary:FFloor",A=g.expr("KismetMathLibrary:Multiply_DoubleDouble",A=portion,B=g.expr("KismetMathLibrary:Conv_IntToDouble",InInt=count)))
    index=g.expr("KismetMathLibrary:Add_IntInt",A=g.get("First"),B=offset)
    moved=g.run(show,"Actor:K2_SetActorLocationAndRotation",self=ghost,NewLocation=g.at(g.get("Trail"),index),NewRotation=g.at(g.get("Facing"),index))
    skeletal=g.expr("Actor:GetComponentByClass",self=ghost,ComponentClass="/Script/Engine.SkeletalMeshComponent")
    skeletal_ok,_=g.branch(moved,g.expr("KismetSystemLibrary:IsValid",Object=skeletal))
    anim=g.expr("SkeletalMeshComponent:GetAnimInstance",self=skeletal)
    anim_ok,_=g.branch(skeletal_ok,g.expr("KismetSystemLibrary:IsValid",Object=anim))
    pose_ok,_=g.branch(anim_ok,g.expr("KismetArrayLibrary:Array_IsValidIndex",TargetArray=g.get("EchoPoses"),IndexToTest=index))
    set_pose=g.run(pose_ok,"KismetSystemLibrary:SetStructurePropertyByName",Object=anim,PropertyName="RewindPose",Value=g.at(g.get("EchoPoses"),index))
    g.run(set_pose,"KismetSystemLibrary:SetBoolPropertyByName",Object=anim,PropertyName="bIsRewinding",Value="true")
    return bp.apply_graph_spec(asset_path,"EventGraph",g.serialize(),save=save)


def author_paired_gate(asset_path, replay_path, plate_a_tag, plate_b_tag, exit_tag,
                       echo_tag, plate_radius=115.0, exit_radius=60.0, restart_key="R", save=False):
    """Author a two-occupant gate and a fresh-attempt restart on the possessing character."""
    import unreal
    tags=(plate_a_tag,plate_b_tag,exit_tag,echo_tag)
    if not all(tags) or len(set(tags))!=4 or min(plate_radius,exit_radius)<=0:
        raise ValueError("Use distinct scene tags and positive plate/exit radii")
    replay=bp._load_blueprint(unreal,_safe_package(replay_path))
    cls=replay.generated_class().get_path_name()
    if "Replaying" not in {str(v).split(".")[-1] for v in unreal.BlueprintEditorLibrary.list_member_variable_names(replay)}:
        raise ValueError("The replay component must expose its Replaying state")
    g=Graph(unreal,_component(unreal,asset_path))
    begin=g.event("ReceiveBeginPlay")
    for tag,member in zip(tags,("PlateA","PlateB","ExitActor","EchoActor")):
        g.var(member,ACTOR)
        begin=g.tagged(begin,tag,member)
    for v in ("GateReady","GateOpen","Won","AOccupied","BOccupied"):g.var(v,"bool")
    owner=g.expr("ActorComponent:GetOwner")
    rec=g.expr("Actor:GetComponentByClass",self=owner,ComponentClass=cls)
    ready,_=g.branch(begin,g.expr("KismetSystemLibrary:IsValid",Object=rec))
    g.set(ready,"GateReady","true")
    tick,_=g.branch(g.event("ReceiveTick"),g.get("GateReady"))
    restart,check=g.branch(tick,_key(g,restart_key))
    level=g.call("GameplayStatics:GetCurrentLevelName",execute=restart,bRemovePrefixString="true")
    g.run((level,"then"),"GameplayStatics:OpenLevel",
          LevelName=g.expr("KismetStringLibrary:Conv_StringToName",InString=(level,"ReturnValue")))
    _,check=g.branch(check,g.get("Won"))
    def location(obj):return g.expr("Actor:K2_GetActorLocation",self=obj)
    def near(obj,target,radius):
        # An upright character's origin is above its feet. Include a separate
        # vertical bound so another storey cannot activate the same plates.
        a,b=location(obj),location(target)
        xy=g.expr("KismetMathLibrary:Vector_Distance2D",V1=a,V2=b)
        az=g.call("KismetMathLibrary:BreakVector",InVec=a)
        bz=g.call("KismetMathLibrary:BreakVector",InVec=b)
        dz=g.expr("KismetMathLibrary:Abs",A=g.expr("KismetMathLibrary:Subtract_DoubleDouble",A=(az,"Z"),B=(bz,"Z")))
        return both(g.expr("KismetMathLibrary:LessEqual_DoubleDouble",A=xy,B=radius),
                    g.expr("KismetMathLibrary:LessEqual_DoubleDouble",A=dz,B=145))
    def both(a,b):return g.expr("KismetMathLibrary:BooleanAND",A=a,B=b)
    def either(a,b):return g.expr("KismetMathLibrary:BooleanOR",A=a,B=b)
    def invert(a):return g.expr("KismetMathLibrary:Not_PreBool",A=a)
    ghost=g.get("EchoActor")
    a,b=g.get("PlateA"),g.get("PlateB")
    player_a,player_b=near(owner,a,plate_radius),near(owner,b,plate_radius)
    replaying=g.get("Replaying",rec,cls)
    echo_a=both(replaying,near(ghost,a,plate_radius))
    echo_b=both(replaying,near(ghost,b,plate_radius))
    check=g.set(check,"AOccupied",either(player_a,echo_a))
    check=g.set(check,"BOccupied",either(player_b,echo_b))
    opposite=either(both(player_a,echo_b),both(player_b,echo_a))
    check=g.set(check,"GateOpen",opposite)
    door=g.get("ExitActor")
    check=g.run(check,"Actor:SetActorHiddenInGame",self=door,bNewHidden=g.get("GateOpen"))
    check=g.run(check,"Actor:SetActorEnableCollision",self=door,bNewActorEnableCollision=invert(g.get("GateOpen")))
    relative=g.expr("KismetMathLibrary:Subtract_VectorVector",A=location(owner),B=location(door))
    along=g.expr("KismetMathLibrary:Dot_VectorVector",A=relative,B=g.expr("Actor:GetActorForwardVector",self=door))
    crossed=both(near(owner,door,exit_radius),g.expr("KismetMathLibrary:GreaterEqual_DoubleDouble",A=along,B=0))
    won,keep_tracking=g.branch(check,both(g.get("GateOpen"),crossed))
    crossing_branch=won[0]
    won=g.set(won,"Won","true")
    won=g.run(won,"ActorComponent:SetComponentTickEnabled",self=rec,bEnabled="false")
    won=g.run(won,"Actor:SetActorHiddenInGame",self=ghost,bNewHidden="true")
    for field in ("AOccupied","BOccupied","GateOpen"):won=g.set(won,field,"false")
    message=g.run(won,"KismetSystemLibrary:PrintString",InString="Escaped! Press "+restart_key+" to play again.",Duration=15)
    # A fast pawn can cross the whole doorway between two ticks. Carry the
    # previous sample and the physical gate state into the next crossing test.
    g.var("PreviousPawnLocation","vector")
    g.var("PreviouslyOpen","bool")
    previous=g.get("PreviousPawnLocation")
    previous_offset=g.expr("KismetMathLibrary:Subtract_VectorVector",A=previous,B=location(door))
    previous_along=g.expr("KismetMathLibrary:Dot_VectorVector",A=previous_offset,
                          B=g.expr("Actor:GetActorForwardVector",self=door))
    nearest=g.expr("KismetMathLibrary:FindClosestPointOnSegment",Point=location(door),
                   SegmentStart=previous,SegmentEnd=location(owner))
    inside=g.expr("KismetMathLibrary:LessEqual_DoubleDouble",
                  A=g.expr("KismetMathLibrary:Vector_Distance",V1=nearest,V2=location(door)),B=exit_radius)
    swept=both(g.get("PreviouslyOpen"),both(inside,both(
        g.expr("KismetMathLibrary:Less_DoubleDouble",A=previous_along,B=0),
        g.expr("KismetMathLibrary:GreaterEqual_DoubleDouble",A=along,B=0))))
    condition=next(link for link in g.links if link["target_node"]==crossing_branch and link["target_pin"]=="Condition")
    endpoint=(condition["source_node"],condition["source_pin"])
    g.links.remove(condition)
    g.link(either(endpoint,swept),crossing_branch,"Condition")
    sampled=g.set(keep_tracking,"PreviousPawnLocation",location(owner))
    g.set(sampled,"PreviouslyOpen",g.get("GateOpen"))
    unlocked=g.run(message,"Actor:SetActorEnableCollision",self=door,bNewActorEnableCollision="false")
    g.run(unlocked,"Actor:SetActorHiddenInGame",self=door,bNewHidden="true")
    return bp.apply_graph_spec(asset_path,"EventGraph",g.serialize(),save=save)

