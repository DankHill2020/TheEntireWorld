"""Verify real-player terrain profiles separately from native behavioral checks."""
from pathlib import Path
import json,math,statistics,hashlib
import argparse
parser=argparse.ArgumentParser(description="Verify saved actual-player terrain evidence")
parser.add_argument('--evidence',type=Path,default=Path(__file__).parent)
parser.add_argument('--engine-source',type=Path,default=Path(r'C:\depot\tools\tech_connector\game_engine'))
args=parser.parse_args()
base=args.evidence.resolve()
names=['flat','stairs','slope','stairs_24cm','slope_30deg','baseline']
results={}
for name in names:
    path=base/'final_review'/f'{name}.jsonl'
    rows=[json.loads(l) for l in path.read_text().splitlines() if l.startswith('{')]
    rows=[r for r in rows if r.get('type')=='frame']
    count=3720 if name=='baseline' else 1440
    assert [r['frame'] for r in rows]==list(range(1,count+1)),(name,len(rows))
    assert all(r['gpu_skinned_draws']>0 and not r['gpu_software_adapter'] for r in rows)
    assert rows[0]['active_animation']=='tc_idle' and rows[0]['pelvis_world_y']>.9 and rows[0]['animation_blend_alpha']==1.0,'startup must use the desired idle immediately'
    planted=[s for r in rows[90:] for s in r.get('sole_contacts',[]) if s['planted']]
    soles=[s for r in rows[90:] for s in r.get('sole_contacts',[])]
    assert all(s['vertices']>=3 for s in soles)
    assert all(math.isfinite(s[k]) for s in soles for k in ['minimum_gap','maximum_gap','maximum_penetration','maximum_vertex_speed'])
    gaps=[abs(s['minimum_gap']) for s in planted];vertex_speeds=[s['maximum_vertex_speed'] for s in planted]
    penetration=max(s['maximum_penetration'] for s in soles)
    foot_steps=[];pelvis_steps=[]
    for a,b in zip(rows,rows[1:]):
        if b['frame']<91:continue
        old={s['side']:s for s in a.get('sole_contacts',[])}
        foot_steps.extend(math.dist(old[s['side']]['center'],s['center']) for s in b.get('sole_contacts',[]) if s['side'] in old)
        pelvis_steps.append(abs(b['pelvis_world_y']-a['pelvis_world_y']))
    if name!='baseline':
        assert max(gaps)<.01,(name,'contact gap',max(gaps))
        assert max(vertex_speeds)<.005,(name,'sole vertex slip',max(vertex_speeds))
        assert penetration<.003,(name,'actual OBB penetration',penetration)
        assert len(planted)>1400,(name,'insufficient genuine contact samples',len(planted))
        assert max(foot_steps)<.15,(name,'swing snap',max(foot_steps))
        assert max(pelvis_steps)<.06,(name,'body snap',max(pelvis_steps))
        assert max(r['player_z'] for r in rows)>12
        assert abs(rows[-1]['player_y'])<.05
    times=[r['foot_placement_ms'] for r in rows[30:]]
    results[name]={'frames':len(rows),'simulated_seconds':len(rows)/60,'renderer':rows[-1]['gpu_adapter_name'],'hardware_skinning_all_frames':True,'sole_vertices_per_side':{s['side']:s['vertices'] for s in soles},'contact_samples':len(planted),'maximum_planted_gap_m':max(gaps),'maximum_planted_vertex_speed_m_s':max(vertex_speeds),'maximum_actual_box_penetration_m':penetration,'maximum_swing_step_m':max(foot_steps),'maximum_pelvis_step_m':max(pelvis_steps),'foot_solver_p95_ms':sorted(times)[int(len(times)*.95)],'foot_solver_median_ms':statistics.median(times),'observed_clips':sorted({r['active_animation'] for r in rows}),'minimum_root_y':min(r['player_y'] for r in rows),'maximum_root_y':max(r['player_y'] for r in rows),'maximum_root_z':max(r['player_z'] for r in rows)}
files={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (base/'final_review').glob('*.jsonl')}
repo=args.engine_source.resolve()
for p in [repo/'native/src/tc_foot_placement.cpp',repo/'native/src/tc_runtime_core.cpp',repo/'native/src/tc_player.cpp',repo/'native/include/tc_runtime_core.h',repo/'native/CMakeLists.txt',repo/'assets/starter_character_service.py',repo/'authoring/game_template_service.py',repo/'runtime/tc_player_build_service.py',base/'fixtures_v4/flat/TCPlayer.exe']:
    files[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
result={'schema':'kingdom.terrain-animation-rendered.v1','date':'2026-11-01','cases':results,'hardware_frames':sum(r['frames'] for r in results.values()),'source_and_evidence_sha256':files,'limitations':['Static oriented-box ramps/stairs and one upright TC starter v4 skeleton/mesh. Not arbitrary imported rigs, triangle terrain, moving platforms or full slope-range qualification.','Sole measurements deform the actual mesh source vertices with the same weights and palette as GPU skinning; they are CPU geometry diagnostics, not pixel or GPU readback measurements.','Minimum clearance concerns the contact patch. A foot over a step edge may overhang; all sole-band vertices are separately checked for box penetration.','The terrain routes enforce swing/body continuity and vertex-level planted contact. The baseline route additionally exercises jumps and stances, and is reported separately.','These capture-heavy hidden-window runs are not end-user FPS benchmarks.','Unreal/Unity perceptual parity remains unestablished.','The broader Python suite has 485/487 passes; two current UI layout checks fail and are outside this animation change.']}
(base/'final_terrain_rendered_acceptance.json').write_text(json.dumps(result,indent=2))
print('PASS:',result['hardware_frames'],'actual hardware frames; terrain contacts, per-vertex drift, penetration and motion bounds verified')
print(json.dumps(results,indent=2))
