import asyncio
import sys
from pathlib import Path
from unittest import mock

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


import wechat_decrypt_tool.key_service as key_service
from wechat_decrypt_tool.image_key_resolver import (
    ImageKeyResolution,
    TemplateScanResult,
    V2Template,
    derive_image_keys,
)


def _encrypted_jpeg_block(aes_key: str) -> bytes:
    plaintext = b"\xff\xd8\xff" + (b"\x00" * 13)
    encryptor = Cipher(algorithms.AES(aes_key.encode("ascii")), modes.ECB()).encryptor()
    return encryptor.update(plaintext) + encryptor.finalize()


def _template_scan(tmp_path: Path, xor_key: int = 0x8A) -> TemplateScanResult:
    return TemplateScanResult(
        templates=(
            V2Template(
                path=tmp_path / "sample_t.dat",
                ciphertext=b"\x00" * 16,
                mtime_ns=1,
                tail_xor_key=xor_key,
            ),
        ),
        inferred_xor_key=xor_key,
        used_fallback=False,
        files_scanned=1,
    )


def test_verified_weflow_resolver_wins_and_persists_canonical_account(tmp_path: Path) -> None:
    wxid_dir = tmp_path / "xwechat_files" / "wxid_demo_abcd"
    wxid_dir.mkdir(parents=True)
    scan = _template_scan(tmp_path)
    resolution = ImageKeyResolution(
        code=138,
        wxid="wxid_demo",
        xor_key=0x8A,
        aes_key="1234567890abcdef",
        verified=True,
        template_path=scan.templates[0].path,
        inferred_xor_key=0x8A,
    )

    with mock.patch.object(
        key_service, "_resolve_wxid_dir_for_image_key", return_value=wxid_dir
    ), mock.patch.object(
        key_service, "get_account_keys_from_store", return_value={}
    ), mock.patch.object(
        key_service,
        "try_get_local_image_keys",
        side_effect=AssertionError("deterministic resolver should win before native extraction"),
    ), mock.patch.object(
        key_service, "parse_global_config", return_value={"wxid": "wxid_demo"}
    ), mock.patch.object(
        key_service, "scan_v2_templates", return_value=scan
    ), mock.patch.object(
        key_service, "resolve_local_image_key", return_value=resolution
    ) as resolver_mock, mock.patch.object(
        key_service, "upsert_account_keys_in_store"
    ) as upsert_mock:
        assert not hasattr(key_service, "fetch_and_save_remote_keys")
        result = asyncio.run(
            key_service.get_image_key_integrated_workflow(
                "wxid_demo", db_storage_path=str(wxid_dir / "db_storage")
            )
        )

    assert result["verified"] is True
    assert result["source"] == "weflow_local_verified"
    assert result["wxid"] == "wxid_demo_abcd"
    assert result["matched_wxid"] == "wxid_demo"
    assert result["xor_key"] == "0x8A"
    assert result["aes_key"] == "1234567890abcdef"
    assert resolver_mock.call_args.kwargs["template_scan"] is scan
    persisted = upsert_mock.call_args.kwargs
    assert persisted["account"] == "wxid_demo_abcd"
    assert set(persisted["aliases"]) == {"wxid_demo"}
    assert persisted["image_key_verified"] is True
    assert persisted["image_key_source"] == "weflow_local_verified"
    assert persisted["image_key_source_wxid_dir"] == str(wxid_dir)
    assert persisted["image_key_code"] == 138


def test_native_pair_is_accepted_only_after_v2_verification_for_custom_folder(tmp_path: Path) -> None:
    wxid_dir = tmp_path / "xwechat_files" / "custom_account_abcd"
    wxid_dir.mkdir(parents=True)
    scan = _template_scan(tmp_path, xor_key=0xD0)
    native = {
        "wxid": "wxid_internal",
        "xor_key": "0xD0",
        "aes_key": "fedcba0987654321",
    }

    with mock.patch.object(
        key_service, "_resolve_wxid_dir_for_image_key", return_value=wxid_dir
    ), mock.patch.object(
        key_service, "get_account_keys_from_store", return_value={}
    ), mock.patch.object(
        key_service, "try_get_local_image_keys", return_value=[native]
    ), mock.patch.object(
        key_service, "parse_global_config", return_value={"wxid": "wxid_internal"}
    ), mock.patch.object(
        key_service, "scan_v2_templates", return_value=scan
    ), mock.patch.object(
        key_service, "verify_key_pair", return_value=True
    ) as verify_mock, mock.patch.object(
        key_service, "resolve_local_image_key", return_value=None
    ) as resolver_mock, mock.patch.object(
        key_service, "upsert_account_keys_in_store"
    ) as upsert_mock:
        assert not hasattr(key_service, "fetch_and_save_remote_keys")
        result = asyncio.run(
            key_service.get_image_key_integrated_workflow(
                "custom_account", db_storage_path=str(wxid_dir / "db_storage")
            )
        )

    resolver_mock.assert_called_once()
    verify_mock.assert_called_once_with(0xD0, "fedcba0987654321", scan, require_xor_match=True)
    assert result["source"] == "native_v2_verified"
    assert result["verified"] is True
    assert result["wxid"] == "custom_account_abcd"
    assert result["matched_wxid"] == "wxid_internal"
    persisted = upsert_mock.call_args.kwargs
    assert persisted["account"] == "custom_account_abcd"
    assert set(persisted["aliases"]) == {"wxid_internal"}


def test_unverified_native_name_match_requires_manual_entry_without_persisting(tmp_path: Path) -> None:
    wxid_dir = tmp_path / "xwechat_files" / "wxid_demo_abcd"
    wxid_dir.mkdir(parents=True)
    empty_scan = TemplateScanResult(templates=(), inferred_xor_key=None, used_fallback=False, files_scanned=0)

    with mock.patch.object(
        key_service, "_resolve_wxid_dir_for_image_key", return_value=wxid_dir
    ), mock.patch.object(
        key_service, "get_account_keys_from_store", return_value={}
    ), mock.patch.object(
        key_service,
        "try_get_local_image_keys",
        return_value=[{"wxid": "wxid_demo", "xor_key": "0x8A", "aes_key": "1234567890abcdef"}],
    ), mock.patch.object(
        key_service, "parse_global_config", return_value={"wxid": "wxid_demo"}
    ), mock.patch.object(
        key_service, "scan_v2_templates", return_value=empty_scan
    ), mock.patch.object(
        key_service, "resolve_local_image_key", return_value=None
    ), mock.patch.object(
        key_service, "upsert_account_keys_in_store"
    ) as upsert_mock:
        with pytest.raises(RuntimeError, match="未能在本地验证图片密钥，请手动填写"):
            asyncio.run(
                key_service.get_image_key_integrated_workflow(
                    "wxid_demo", db_storage_path=str(wxid_dir / "db_storage")
                )
            )

    upsert_mock.assert_not_called()


def test_verified_cache_bound_to_current_wxid_dir_skips_all_probes(tmp_path: Path) -> None:
    wxid_dir = tmp_path / "xwechat_files" / "wxid_demo_abcd"
    wxid_dir.mkdir(parents=True)
    cached = {
        "image_xor_key": "0x8A",
        "image_aes_key": "1234567890abcdef",
        "image_key_verified": True,
        "image_key_source": "weflow_local_verified",
        "image_key_source_wxid_dir": str(wxid_dir.resolve()),
        "image_key_derived_wxid": "wxid_demo",
        "image_key_code": 138,
    }
    empty_scan = TemplateScanResult(
        templates=(),
        inferred_xor_key=None,
        used_fallback=False,
        files_scanned=0,
    )

    with mock.patch.object(
        key_service, "_resolve_wxid_dir_for_image_key", return_value=wxid_dir
    ), mock.patch.object(
        key_service, "get_account_keys_from_store", return_value=cached
    ), mock.patch.object(
        key_service, "try_get_local_image_keys", side_effect=AssertionError("cache should win")
    ), mock.patch.object(
        key_service, "scan_v2_templates", return_value=empty_scan
    ):
        assert not hasattr(key_service, "fetch_and_save_remote_keys")
        result = asyncio.run(
            key_service.get_image_key_integrated_workflow(
                "wxid_demo", db_storage_path=str(wxid_dir / "db_storage")
            )
        )

    assert result["source"] == "verified_cache"
    assert result["verified"] is True
    assert result["wxid"] == "wxid_demo_abcd"


def test_verified_derived_cache_is_rechecked_against_newest_template(tmp_path: Path) -> None:
    wxid = "wxid_demo"
    old_code = 100
    current_code = 200
    old_keys = derive_image_keys(old_code, wxid)
    current_keys = derive_image_keys(current_code, wxid)
    scan = TemplateScanResult(
        templates=(
            V2Template(
                path=tmp_path / "current_t.dat",
                ciphertext=_encrypted_jpeg_block(current_keys.aes_key),
                mtime_ns=2,
                tail_xor_key=current_keys.xor_key,
            ),
        ),
        inferred_xor_key=current_keys.xor_key,
        used_fallback=False,
        files_scanned=1,
    )
    stale_cache = {
        "matched_wxid": wxid,
        "xor_key": f"0x{old_keys.xor_key:02X}",
        "aes_key": old_keys.aes_key,
        "cached_source": "weflow_local_verified",
        "code": old_code,
    }
    current_cache = {
        **stale_cache,
        "xor_key": f"0x{current_keys.xor_key:02X}",
        "aes_key": current_keys.aes_key,
        "code": current_code,
    }

    assert not key_service._verified_image_key_cache_matches_templates(stale_cache, scan)
    assert key_service._verified_image_key_cache_matches_templates(current_cache, scan)


@pytest.mark.parametrize("private_field", ["weixinIDFolder", "fileBytes", "crcBytes"])
def test_image_key_lookup_cannot_send_private_fields_or_persist_a_remote_response(private_field: str) -> None:
    from test_image_key_privacy import assert_private_local_miss

    assert_private_local_miss(private_field)
