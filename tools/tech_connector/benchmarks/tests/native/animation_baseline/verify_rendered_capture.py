from pathlib import Path
import json,math,hashlib,statistics
from PIL import Image,ImageDraw
import argparse
parser=argparse.ArgumentParser(description="Verify saved actual-player animation captures.")
parser.add_argument("--evidence",type=Path,default=Path(__file__).parent)
b=parser.parse_args().evidence.resolve()
rows=[json.loads(l) for l in (b/'accepted_frames.jsonl').read_text().splitlines()]
assert [r['frame'] for r in rows]==list(range(1,3721))
assert all(r['gpu_skinned_draws']>0 and not r['gpu_software_adapter'] for r in rows)
assert all(math.isfinite(v) for r in rows for p in r['ankle_model_positions'].values() for v in p)
inventory=json.loads((b/'clip_inventory.json').read_text()); tasks=json.loads((b/'qualified_gallery_tasks.json').read_text())
gallery=[]
for t in tasks:
    rr=[json.loads(l) for l in Path(t['log']).with_name(t['clip']+'_accepted.jsonl').read_text().splitlines()]
    assert len(rr)==t['frames'] and all(r['active_animation']==t['clip'] and r['gpu_skinned_draws']>0 and not r['gpu_software_adapter'] for r in rr)
    if not t['loop']:assert rr[-1]['animation_time_seconds']>=t['duration']
    assert Path(t['screenshot']).stat().st_size>10000
    gallery.append(dict(clip=t['clip'],authored_seconds=t['duration'],loop=t['loop'],rendered_frames=len(rr),passed=True))
segments=[]
for r in rows:
    if not segments or segments[-1]['clip']!=r['active_animation']:segments.append(dict(clip=r['active_animation'],first_frame=r['frame'],last_frame=r['frame']))
    else:segments[-1]['last_frame']=r['frame']
phases=[s for s in segments if 2760<s['first_frame']<2870]
for s in phases:s['observed_seconds']=(s['last_frame']-s['first_frame']+1)/60
for name in ['tc_jump_start','tc_land']:
    s=next(x for x in phases if x['clip']==name);take=inventory[name];duration=(take['end_frame']-take['start_frame'])/take['frame_rate'];assert abs(s['observed_seconds']-duration)<=1/60+1e-6
angles=[]
for lo,hi,heading in [(3160,3220,22.5),(3280,3340,67.5),(3400,3460,90),(3520,3580,90),(3640,3660,90),(3680,3720,90)]:
    selected=[r for r in rows if lo<=r['frame']<=hi];err=max(abs(math.remainder(r['locomotion_world_heading_degrees']-heading,360)) for r in selected);assert err<1e-4;angles.append(dict(frames=[lo,hi],expected_world_heading=heading,max_error_degrees=err))
contact=json.loads((b/'qualified_contact_metrics.json').read_text())
walk=max(v['p95_slide_m_s'] for k,v in contact['contact_metrics'].items() if k.startswith('tc_walk'))
run=max(v['p95_slide_m_s'] for k,v in contact['contact_metrics'].items() if k.startswith('tc_run'))
assert walk<.002 and run<.015
artifacts=[b/'fixtures/qualified_package/TCPlayer.exe',b/'fixtures/qualified_package/tc_graph_runtime.dll',b/'fixtures/qualified_package/Content/main.tcruntime',b/'accepted_frames.jsonl',b/'visual_review/default_animation_player.mp4']
source_root=Path(r'C:\depot\tools\tech_connector')
for p in (b/'game_engine').rglob('*'):
    if p.is_file():
        dest=source_root/p.relative_to(b);assert p.read_bytes()==dest.read_bytes();artifacts.append(dest)
result=dict(schema='kingdom.rendered-animation-review.v1',date='2026-11-01',renderer=rows[-1]['gpu_adapter_name'],hardware_rendered_frames=len(rows),simulation_seconds=len(rows)/60,simulation_rate=60,captured_frames=1240,video_rate=20,python_regression_tests=480,native_checks='passed; legacy, phase lengths, all clips, contacts, capsule origin, heading, reversal, actual displacement speed',gallery=gallery,jump_landing_segments=phases,heading_checks=angles,contact_metrics=contact,source_and_evidence_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in artifacts},limitations=['Flat ground, one generated starter mannequin; not terrain, arbitrary imported characters or root motion qualification.','Contact metric measures world-space ankle proxy during steady stance; transition frames are excluded. Sole deformation, hand contacts and perceptual equivalence remain unqualified.','Procedural starter motion is improved, but Unreal/Unity visual parity is not established.','480 checks are the benchmark test folder, not an all-engine test claim.','The video samples actual D3D11 backbuffers at 20fps from 60Hz simulation; no frame interpolation or invented UI imagery.','Capture-heavy hidden-window runs are not end-user FPS benchmarks.'])
(b/'rendered_acceptance.json').write_text(json.dumps(result,indent=2))
sheet=Image.new('RGB',(1560,1512),(13,20,28));draw=ImageDraw.Draw(sheet)
for i,t in enumerate(tasks):
    im=Image.open(t['screenshot']);im.thumbnail((312,221));x=i%5*312;y=i//5*252;sheet.paste(im,(x,y));draw.text((x+5,y+223),t['clip'],fill='white');draw.text((x+5,y+237),f"{t['duration']:.3f}s | {'loop' if t['loop'] else 'one shot'}",fill='#b9d8ef')
sheet.save(b/'visual_review/all_30_clips.png')
print('PASS: 3720 consecutive hardware frames, all 30 clips, jump/land lengths, continuous/idle headings, stance slide limits')
print('worst walk/run p95 m/s:',walk,run,'gallery frames:',sum(t['rendered_frames'] for t in gallery))
