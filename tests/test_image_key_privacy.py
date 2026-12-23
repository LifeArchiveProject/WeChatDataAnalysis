import ast
from pathlib import Path

import wechat_decrypt_tool


PACKAGE = Path(wechat_decrypt_tool.__file__).resolve().parent
SERVICE = ast.parse((PACKAGE / "key_service.py").read_text(encoding="utf-8"))
FUNCTIONS = {
    node.name: node for node in SERVICE.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}


def test_key_service_has_no_network_client() -> None:
    imports = set()
    for node in ast.walk(SERVICE):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])

    assert not imports & {"httpx", "requests", "aiohttp", "http", "urllib", "urllib3", "socket"}


def test_image_key_lookup_cannot_submit_account_configuration() -> None:
    names = {node.id for node in ast.walk(SERVICE) if isinstance(node, ast.Name)}
    names.update(node.attr for node in ast.walk(SERVICE) if isinstance(node, ast.Attribute))
    strings = {
        node.value
        for node in ast.walk(SERVICE)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }

    assert "fetch_and_save_remote_keys" not in FUNCTIONS
    assert "fetch_and_save_remote_keys" not in names
    assert "get_wechat_internal_global_config" not in names
    assert not strings & {"weixinIDFolder", "fileBytes", "crcBytes"}
    assert not any("view.free.c3o.re" in value for value in strings)


def assert_private_local_miss(private_field: str = "weixinIDFolder") -> None:
    workflow = FUNCTIONS["get_image_key_integrated_workflow"]
    miss = workflow.body[-1]
    assert isinstance(miss, ast.Raise)
    assert "手动填写" in ast.unparse(miss)
    assert not any(isinstance(node, ast.Constant) and node.value == private_field for node in ast.walk(SERVICE))
    for node in ast.walk(workflow):
        if isinstance(node, ast.Call):
            assert ast.unparse(node.func).split(".")[-1] not in {
                "get_wechat_internal_global_config", "read_bytes", "open", "post", "upsert_account_keys_in_store"
            }


def test_image_key_lookup_reports_a_local_miss_for_manual_entry() -> None:
    assert_private_local_miss()
