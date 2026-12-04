from pathlib import Path

from tech_connector.bridges.gimp import gimp_bridge
from tech_connector.game_engine.integration import dcc_bridge_setup


def test_gimp3_plugin_is_persistent_authorized_and_syntactically_valid():
    source = gimp_bridge.GIMP3_PLUGIN_SOURCE_CODE

    compile(source, gimp_bridge.GIMP3_PLUGIN_FILENAME, "exec")

    assert "Gimp.PDBProcType.PERSISTENT" in source
    assert "_tech_connector_bridge_authorized" in source
    assert "127.0.0.1" in source
    assert "connection.recv(1024 * 1024)" in source


def test_gimp3_install_uses_required_folder_and_matching_filename(tmp_path):
    target = gimp_bridge.install_gimp3_bridge(
        tmp_path / gimp_bridge.GIMP3_PLUGIN_BASENAME,
    )

    assert target == (
        tmp_path
        / gimp_bridge.GIMP3_PLUGIN_BASENAME
        / gimp_bridge.GIMP3_PLUGIN_FILENAME
    )
    assert target.read_text(encoding="utf-8") == gimp_bridge.GIMP3_PLUGIN_SOURCE_CODE
    assert target.parent.name == target.stem


def test_gimp_setup_installs_legacy_and_gimp3_plugins(monkeypatch, tmp_path):
    monkeypatch.setattr(dcc_bridge_setup, "_roaming_app_data_dir", lambda: tmp_path)

    result = dcc_bridge_setup.install_gimp_bridge()

    assert result.ok is True
    assert result.restart_required is True
    installed = {Path(value) for value in result.installed_versions}
    assert tmp_path / "GIMP" / "2.10" / "plug-ins" / gimp_bridge.PLUGIN_FILENAME in installed
    assert (
        tmp_path
        / "GIMP"
        / "3.0"
        / "plug-ins"
        / gimp_bridge.GIMP3_PLUGIN_BASENAME
        / gimp_bridge.GIMP3_PLUGIN_FILENAME
    ) in installed


def test_gimp3_batch_expression_starts_registered_persistent_procedure():
    expression = gimp_bridge.gimp3_bridge_batch_expression()

    assert "tech-connector-bridge-server" in expression
    assert "lookup_procedure" in expression
    assert "procedure.run(config)" in expression
