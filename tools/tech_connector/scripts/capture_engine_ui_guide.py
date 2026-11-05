import os
os.environ["QT_QPA_PLATFORM"]="offscreen"
import sys,tempfile,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from PySide6.QtWidgets import QApplication,QLabel
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtCore import QTimer,QThreadPool
from tech_connector.ui.branding import application_stylesheet
from tech_connector.ui.design_system import component_stylesheet
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor,ASSET_EDITOR_TABLE_STYLE
from tech_connector.ui.game_engine.asset_specialized_editors import BlendSpaceEditorWidget,AnimationControllerDebuggerWidget
from tech_connector.ui.game_engine.reference_pose_dialog import ReferencePoseDialog
from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget
app=QApplication([]);QFontDatabase.addApplicationFont('C:/Windows/Fonts/segoeui.ttf');app.setFont(QFont('Segoe UI',10));app.setStyleSheet(application_stylesheet()+component_stylesheet()+ASSET_EDITOR_TABLE_STYLE)
output=Path(os.environ.get('TC_UI_CAPTURE_OUTPUT',str(Path(__file__).resolve().parents[1]/'docs'/'assets'/'ui')));output.mkdir(exist_ok=True)
def capture(w,name,width,height):
 for label in w.findChildren(QLabel):
  if str(Path(temp).resolve()).casefold() in label.text().casefold():
   text=label.text();start=text.casefold().find(str(Path(temp).resolve()).casefold());label.setText(text[:start]+"ExampleProject"+text[start+len(str(Path(temp).resolve())):])
 w.resize(width,height);w.show();app.processEvents();app.processEvents()
 if not w.grab().save(str(output/name)):raise RuntimeError(name)
 w.hide()
with tempfile.TemporaryDirectory() as temp:
 api=TCEditorAPI(temp)
 skeleton=api.create_skeleton('Example_Humanoid',bones=[{'name':'root','parent':'','reference_pose':{'translation':[0,0,0]}},{'name':'pelvis','parent':'root','reference_pose':{'translation':[0,1,0]}},{'name':'chest','parent':'pelvis','reference_pose':{'translation':[0,.5,0]}},{'name':'head','parent':'chest','reference_pose':{'translation':[0,.4,0]}},{'name':'left_hand','parent':'chest','reference_pose':{'translation':[-.7,0,0]}},{'name':'right_hand','parent':'chest','reference_pose':{'translation':[.7,0,0]}}])
 clip=api.animation.create_clip('Example_TPose_Animation',skeleton_id=skeleton.asset_id,duration_seconds=1,sample_rate=30)
 api.animation.update(clip.asset_id,{'tracks':[{'bone':'pelvis','keys':[{'time':0,'translation':[0,1,0]},{'time':1,'translation':[0,1.05,0]}]}]})
 pose=api.create_pose_asset('Example_Local_Pose',skeleton_id=skeleton.asset_id,bones={'pelvis':{'translation':[0,1.02,0]}})
 editor=DedicatedAssetEditor(temp,api.database);editor.open_asset(skeleton.asset_id)
 editor.pages.setCurrentIndex(next(i for i in range(editor.pages.count()) if editor.pages.tabText(i)=='Hierarchy'))
 capture(editor,'11-skeleton-editor.png',1480,850)
 dialog=ReferencePoseDialog(api,skeleton.asset_id,api.properties(skeleton.asset_id));dialog.source.setCurrentIndex(dialog.source.findData(clip.asset_id));dialog.frame.setValue(15);dialog.preview()
 capture(dialog,'12-reference-pose-options.png',780,740)
 blend=BlendSpaceEditorWidget();blend.load_settings({'dimensions':2,'axes':[{'name':'Strafe','minimum':-1,'maximum':1},{'name':'Forward','minimum':-1,'maximum':1}], 'samples':[{'id':name,'position':p,'clip_asset_id':name} for name,p in [('Idle',[0,0]),('Forward',[0,1]),('Back',[0,-1]),('Left',[-1,0]),('Right',[1,0])]],'preview':{'x':.25,'y':.5}})
 capture(blend,'13-blend-space.png',1100,790)
 debugger=AnimationControllerDebuggerWidget();debugger.load_settings({'parameters':{'speed':{'type':'float','default':2.2}},'layers':[{'id':'base','name':'Base Locomotion','state_machine':{'entry_state':'idle','states':[{'id':'idle','motion':'Example_Idle'},{'id':'walk','motion':'Example_Walk'}],'transitions':[{'id':'start_walk','from':'idle','to':'walk','conditions':[{'parameter':'speed','operator':'>','value':.1}],'blend_seconds':.16}]}}]})
 capture(debugger,'14-controller-debugger.png',1050,720)
 browser=AssetBrowserWidget(temp);browser.refresh();capture(browser,'15-populated-assets.png',1480,950)
 widgets=[editor,dialog,blend,debugger,browser]
 for w in widgets:
  for timer in w.findChildren(QTimer):timer.stop()
 for _ in range(3):app.processEvents();QThreadPool.globalInstance().waitForDone(5000)
 for w in widgets:w.close();w.deleteLater()
 app.processEvents()
print('Captured 5 real Qt widgets; sample data; no live DCC operations or native animation playback.')
