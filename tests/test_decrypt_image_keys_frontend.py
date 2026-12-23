from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read_decrypt_page() -> str:
    return (ROOT / "frontend" / "pages" / "decrypt.vue").read_text(encoding="utf-8")


def read_use_api() -> str:
    return (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")


def test_auto_fetch_only_skips_a_complete_valid_image_key_pair():
    source = read_decrypt_page()

    assert "const existingKeys = normalizeCompleteImageKeys(manualKeys.xor_key, manualKeys.aes_key)" in source
    assert "if (imageKeyInputOrigin.value === 'manual')" in source
    assert "if (existingKeys.ok && imageKeysVerified.value)" in source
    assert "imageKeysVerified.value = keys.image_key_verified === true" in source
    assert "String(manualKeys.xor_key || '').trim() || String(manualKeys.aes_key || '').trim()" not in source
    assert "ok: xor.ok && aes.ok && !!aes.value" in source


def test_auto_fetch_validates_and_assigns_the_complete_response_atomically():
    source = read_decrypt_page()

    assert "const fetchedKeys = normalizeCompleteImageKeys(" in source
    assert "imgRes?.data?.verified === true && fetchedKeys.ok" in source
    assert "manualKeys.xor_key = fetchedKeys.xor.value" in source
    assert "manualKeys.aes_key = fetchedKeys.aes.value" in source
    assert "if (imgRes.data?.xor_key) manualKeys.xor_key" not in source
    assert "if (imgRes.data?.aes_key) manualKeys.aes_key" not in source


def test_auto_fetch_reports_local_parsing_outcomes():
    source = read_decrypt_page()

    assert "正在自动解析并校验图片密钥" in source
    assert "已通过本地解析成功获取图片密钥" in source
    assert "本地解析图片密钥失败" in source
    assert "云端获取图片密钥失败" not in source
    assert "网络请求失败，请手动填写图片密钥" not in source
    assert "云端解析" not in source
    assert "远端候选" not in source
    assert "图片密钥仅在本地解析" in source
    assert "如果输入框为空，请手动填写" in source


def test_complete_manual_image_keys_are_not_overwritten_by_auto_fetch():
    source = read_decrypt_page()

    assert source.count('@input="markImageKeysManual"') == 2
    assert "const imageKeyInputOrigin = ref('empty')" in source
    assert "imageKeyInputOrigin.value = 'manual'" in source
    assert "imageKeyInputOrigin.value = 'prefill'" in source
    assert "imageKeyInputOrigin.value = 'auto'" in source
    assert "invalidateImageKeyRequests()" in source
    assert "if (!isCurrentImageKeyRequest(context) || imageKeyInputOrigin.value === 'manual')" in source
    assert "if (imageKeyInputOrigin.value !== 'manual')" in source


def test_prefill_applies_cached_image_keys_as_one_record_after_await():
    source = read_decrypt_page()

    assert "const cachedPair = normalizeCompleteImageKeys(xorKey, aesKey)" in source
    assert "manualKeys.xor_key = cachedPair.xor.value" in source
    assert "manualKeys.aes_key = cachedPair.aes.value" in source
    assert "manualKeys.xor_key = cachedXor.ok ? cachedXor.value : ''" in source
    assert "manualKeys.aes_key = cachedAes.ok ? cachedAes.value : ''" in source
    assert "!String(manualKeys.xor_key || '').trim()" not in source


def test_verified_image_keys_are_not_downgraded_by_legacy_save_calls():
    source = read_decrypt_page()

    assert source.count("mediaKeys.xor_key && !imageKeysVerified.value") == 2
    assert "media-step:skip-save-verified" in source
    assert "skip-chat:skip-save-verified" in source


def test_memory_scan_button_has_explicit_progress_and_result_states():
    source = read_decrypt_page()

    assert '@click="scanImageKeyMemory"' in source
    assert ':disabled="isImageKeyAcquisitionPending || !imageKeyMemoryScanSupported"' in source
    assert "扫描微信内存" in source
    assert "正在扫描微信进程内存" in source
    assert "内存扫描完成，图片密钥已通过本地图片校验" in source
    assert "内存扫描未找到可验证的图片密钥" in source


def test_memory_scan_uses_runtime_capability_and_explains_missing_resources():
    source = read_decrypt_page()

    assert "const platformCapabilitiesLoaded = ref(false)" in source
    assert "if (!platformCapabilitiesLoaded.value) return false" in source
    assert "if (isMacos.value) return platformCapabilities.value?.image_key_memory_scan === true" in source
    assert "platformCapabilities.value?.platform === 'windows'" in source
    assert "return platformCapabilities.value?.image_key_memory_scan !== false" in source
    assert "platformCapabilities.value?.image_key_memory_scan_note" in source
    assert 'data-testid="image-key-memory-scan-unavailable"' in source
    assert "if (!imageKeyMemoryScanSupported.value)" in source
    assert "imageMemoryScanMessage.value = imageKeyMemoryScanNote.value" in source
    assert "platformCapabilitiesLoaded.value = true" in source
    assert "image_key_memory_scan: !macos" in source


def test_database_key_action_waits_for_platform_detection():
    source = read_decrypt_page()

    assert ':disabled="isGettingDbKey || !platformCapabilitiesLoaded"' in source
    assert ':aria-busy="isGettingDbKey || !platformCapabilitiesLoaded"' in source
    assert 'v-if="isGettingDbKey || !platformCapabilitiesLoaded"' in source
    assert "!platformCapabilitiesLoaded ? '正在检测系统'" in source


def test_macos_database_path_hint_allows_custom_account_directory_names():
    source = read_decrypt_page()

    assert "<账号目录>/db_storage" in source
    assert "账号目录可能是 wxid_... 或自定义名称" in source


def test_macos_database_key_uses_helper_first_and_explicit_lldb_fallback():
    source = read_decrypt_page()

    assert "key_mode: 'macos_private_helper'" in source
    assert "const helperAvailable = platformCapabilities.value?.database_key_extraction === true" in source
    assert "const lldbFallbackAvailable = platformCapabilities.value?.macos_lldb_fallback === true" in source
    assert "受控组件捕获已开始" in source
    assert "完整退出微信程序" in source
    assert "仅退出当前账号" not in source
    assert "数据库解密密钥已通过 macOS 本地受控组件获取成功" in source
    assert "受控组件失败，是否改用本机调试兜底" in source
    assert "临时重签和调试可能触发微信安全提醒" in source
    assert "prepareMacosKeyCapture" in source
    assert "preflightMacosKeyCapture" in source
    assert "captureMacosKey" in source
    assert "cleanupMacosKeyCapture" in source
    assert "打开 WeFlow 项目页" not in source
    assert "https://github.com/hicccc77/WeFlow" not in source
    assert "查看 Mac 获取方式" not in source


def test_macos_lldb_fallback_is_staged_and_recovers_pending_state():
    source = read_decrypt_page()
    api_source = read_use_api()
    progress_source = (ROOT / "frontend" / "lib" / "macos-capture-progress.js").read_text(encoding="utf-8")

    assert "步骤 1 / 3" in source
    assert "已进入聊天，开始预检" in source
    assert "步骤 2 / 3" in source
    assert "已看到二维码，开始监测" in source
    assert "getMacosKeyCaptureStatus" in source
    assert "followMacosCapture" in source
    assert "return statusResponse?.status === 0 ? statusResponse.data : null" in source
    assert "status.monitor_ready === true" in progress_source
    assert "const outcome = await completion" in progress_source
    assert "显示“监测已就绪”前请不要登录微信" in source
    assert "检测到上次未完成的临时调试微信" in source
    assert "if (macosKeyCaptureOwnedByPage.value) void cleanupMacosKeyCapture" in source
    for action in ("prepare", "preflight", "capture", "cancel"):
        assert f"macosKeyCaptureRequest('{action}'" in api_source


def test_macos_fallback_displays_only_a_validated_local_key() -> None:
    source = read_decrypt_page()
    handler = source.index("const runMacosLldbFallback = async")
    end = source.index("const handleGetDbKey = async", handler)
    fallback = source[handler:end]

    assert "response?.data?.db_key" in fallback
    assert "response?.data?.validated === true" in fallback
    assert "response?.data?.key_saved === true" in fallback
    assert "formData.key = key" in fallback
    assert "/^[0-9a-f]{64}$/.test(key)" in fallback
    assert "获取接口仅允许本机访问" in source


def test_macos_database_key_clears_prefill_and_always_starts_real_capture():
    source = read_decrypt_page()

    handler = source.index("const handleGetDbKey = async () =>")
    clear_key = source.index("formData.key = ''", handler)
    request = source.index("const requestRevision = ++dbKeyRequestRevision", handler)
    assert clear_key < request
    assert "const existingDbKey" not in source[handler:request]
    assert "saved_db_key" not in source[handler:request]


def test_saved_database_key_prefill_remains_available_before_macos_recapture():
    source = read_decrypt_page()

    assert "if (imageKeyContextStillSelected(context) && dbKey" in source
    assert "if (!isMacos.value && imageKeyContextStillSelected(context)" not in source
    assert "const cachedPair = normalizeCompleteImageKeys(xorKey, aesKey)" in source


def test_db_key_persistence_failure_warns_without_blocking_image_key_step():
    source = read_decrypt_page()

    warning = "数据库密钥未通过 session/message 跨库认证或保存失败；请查看失败详情，确认账号密钥及数据目录写入权限。"
    assert warning in source
    assert "if (result?.db_key_persisted !== false) return" in source
    assert source.count("showDbKeyPersistenceWarning(") == 2

    fallback_step = source.index("currentStep.value = 1", source.index("decrypt:completed-fallback"))
    fallback_warning = source.index("showDbKeyPersistenceWarning(result)", fallback_step)
    assert fallback_step < fallback_warning

    sse_step = source.index("currentStep.value = 1", source.index("if (data.status === 'completed')"))
    sse_warning = source.index("showDbKeyPersistenceWarning(data)", sse_step)
    assert sse_step < sse_warning


def test_memory_scan_only_applies_a_complete_verified_pair():
    source = read_decrypt_page()

    assert "const scannedKeys = normalizeCompleteImageKeys(" in source
    assert "response?.data?.verified === true && scannedKeys.ok" in source
    assert "manualKeys.xor_key = scannedKeys.xor.value" in source
    assert "manualKeys.aes_key = scannedKeys.aes.value" in source
    assert "imageKeysVerified.value = true" in source
    assert "imageKeyInputOrigin.value = 'memory'" in source


def test_image_key_requests_reject_stale_or_cross_account_responses():
    source = read_decrypt_page()

    assert "const imageKeyPendingCount = ref(0)" in source
    assert "let imageKeyRequestRevision = 0" in source
    assert "const isCurrentImageKeyRequest = (context)" in source
    assert "/^(wxid_[^_\\s]+)_[0-9a-f]{4}$/i" in source
    assert "imageKeyResponseMatchesContext(response?.data?.account, context)" in source
    assert "imageKeyResponseMatchesContext(imgRes?.data?.account, context)" in source
    assert "image-memory-scan:stale-response" in source
    assert "auto-fetch:stale-response" in source
    assert source.count("if (isImageKeyAcquisitionPending.value) return") >= 3


def test_old_account_prefill_cannot_start_a_new_auto_fetch_after_account_switch():
    source = read_decrypt_page()

    assert "let ensureKeysRevision = 0" in source
    assert "const ensureRevision = ++ensureKeysRevision" in source
    assert "const ensureContext = { account: acc, dbStoragePath:" in source
    assert "ensureRevision !== ensureKeysRevision || activeKeyAccount.value !== acc" in source
    assert "activeKeyAccount.value !== acc || !imageKeyContextStillSelected(ensureContext)" in source
    assert "ensure-keys:stale-after-prefill" in source
    stale_guard = source.index("ensure-keys:stale-after-prefill")
    auto_fetch = source.index("await tryAutoFetchImageKeys(acc)", stale_guard)
    assert stale_guard < auto_fetch


def test_memory_scan_api_uses_post_with_account_and_source_paths():
    source = read_use_api()

    assert "const getImageKeyMemory = async (params = {})" in source
    assert "request('/get_image_key_memory'" in source
    assert "method: 'POST'" in source
    assert "db_storage_path: params.db_storage_path || null" in source
    assert "wxid_dir: params.wxid_dir || null" in source
    assert "getImageKeyMemory," in source
