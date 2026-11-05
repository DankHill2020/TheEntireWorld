"""Release boundary and standalone Core regressions."""
import tempfile,unittest,json,shutil,subprocess
from pathlib import Path
from unittest.mock import patch
from tech_connector.packaging import stage_package as packaging
from tech_connector.services.unreal import unreal_capability_inventory_service as inventory

class DesktopBetaPackagingTests(unittest.TestCase):
    def manifest(self):
        return {'tiers':{'core':{'include':['README.md'],'required_files':['README.md','tech_connector/mobile_apk/TechConnector-Mobile.apk']}}}

    def test_normal_package_still_requires_signed_apk(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'README.md').write_text('fixture')
            with patch.object(packaging,'repo_root',return_value=root),patch.object(packaging,'load_manifest',return_value=self.manifest()):
                with self.assertRaisesRegex(RuntimeError,'Mobile.apk'):
                    packaging.stage_package('core',root/'output')

    def test_explicit_desktop_beta_records_missing_mobile(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'README.md').write_text('fixture')
            with patch.object(packaging,'repo_root',return_value=root),patch.object(packaging,'load_manifest',return_value=self.manifest()):
                out=packaging.stage_package('core',root/'output',desktop_only_beta=True)
            self.assertIn('Not production qualified',(out/'DESKTOP_ONLY_BETA.txt').read_text())
            self.assertFalse((out/'tech_connector/mobile_apk/TechConnector-Mobile.apk').exists())

    def test_missing_optional_plugin_does_not_break_core_inventory(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(inventory,'PLUGIN_MANIFEST_PATH',Path(temp)/'absent.json'):
            self.assertEqual({'capabilities':[]},inventory._load_plugin_manifest())
            self.assertEqual(set(),inventory._parse_header_functions(Path(temp)/'absent.h'))

    def test_desktop_beta_cannot_build_production_installer(self):
        script=Path(packaging.__file__).parent/'windows/build_windows_package.ps1'
        source=script.read_text()
        shell=shutil.which('pwsh')
        if not shell:self.skipTest('PowerShell is required to evaluate the release guard.')
        probe=r"""
$tokens=$null; $parseErrors=$null
$tree=[System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$parseErrors)
if ($parseErrors.Count) {throw 'Build script does not parse'}
$guard=$tree.Find({param($n) $n -is [System.Management.Automation.Language.IfStatementAst] -and $n.Extent.Text -match 'DesktopOnlyBeta'},$false)
$sign=$tree.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Sign-ReleaseFile'},$false)
if (-not $guard -or -not $sign -or $guard.Extent.StartOffset -ge $sign.Extent.StartOffset) {throw 'Missing early desktop release guard'}
$block=[ScriptBlock]::Create($guard.Extent.Text)
$rows=foreach ($DesktopOnlyBeta in @($false,$true)) {foreach ($BetaCandidate in @($false,$true)) {foreach ($Mode in @('stage','freeze','beta-installer','installer')) {
 $rejected=$false;try {& $block}catch {$rejected=$true}
 [pscustomobject]@{desktop=$DesktopOnlyBeta;beta=$BetaCandidate;mode=$Mode;rejected=$rejected}
}}}
ConvertTo-Json -Compress -InputObject @($rows)
"""
        with tempfile.TemporaryDirectory() as temp:
            harness=Path(temp)/'release_guard_probe.ps1';harness.write_text(probe)
            result=subprocess.run([shell,'-NoProfile','-NonInteractive','-File',str(harness),str(script)],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        rows=json.loads(result.stdout);self.assertEqual(len(rows),16)
        for row in rows:
            with self.subTest(**row):
                expected=row['desktop'] and (not row['beta'] or row['mode'] not in {'freeze','beta-installer'})
                self.assertEqual(row['rejected'],expected)



