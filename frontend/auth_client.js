/**
 * LinYuanClaw 授权校验模块 v1
 * 在主程序 boot() 之前执行，验证用户身份和有效期
 * 
 * 功能：
 *  - 登录/注册（激活码+密码）
 *  - Machine ID 生成（系统硬件指纹，绑定授权，重装系统不变）
 *  - 设备登录（一号一登，新设备踢掉旧设备）
 *  - 记住登录（同电脑关闭重开自动登录，换电脑强制重登）
 *  - 强制重登周期（可配置 N 天必须重新输一次密码）
 *  - 心跳机制（定期上报，检测过期/强制下线/被踢/维护模式）
 *  - 激活码续期
 *  - 公告获取
 */
(function() {
  'use strict';

  // ========== 登录页 i18n（仅 zh-CN / en）==========
  var _authLang = (function() {
    // 优先读取主界面语言偏好，其次读 auth 专用，默认中文
    var saved = localStorage.getItem('linyuanclaw_lang') || localStorage.getItem('linyuanclaw_auth_lang') || 'zh-CN';
    return (saved === 'en') ? 'en' : 'zh-CN';
  })();

  var _authDict = {
    // -- 登录页 --
    'close_app':                { 'zh-CN': '关闭程序', 'en': 'Close' },
    'last_login_code':          { 'zh-CN': '上次登录的激活码', 'en': 'Last activation code' },
    'quick_login':              { 'zh-CN': '一键登录 →', 'en': 'Quick Login →' },
    'or':                       { 'zh-CN': '或', 'en': 'or' },
    'code_placeholder':         { 'zh-CN': '激活码', 'en': 'Activation Code' },
    'password_placeholder':     { 'zh-CN': '密码', 'en': 'Password' },
    'agree_prefix':             { 'zh-CN': '我已阅读并同意', 'en': 'I have read and agree to ' },
    'agreement_link':           { 'zh-CN': '《用户服务与风险告知协议》', 'en': 'Terms of Service' },
    'enter_btn':                { 'zh-CN': '进入界面', 'en': 'Enter' },
    'forgot_pwd':               { 'zh-CN': '忘记密码？', 'en': 'Forgot password?' },
    'generate_code':            { 'zh-CN': '生成激活码', 'en': 'Generate Code' },
    'use_code_enter':           { 'zh-CN': '使用激活码进入界面', 'en': 'Enter with activation code' },
    'free_trial':               { 'zh-CN': '新用户免费试用', 'en': 'Free trial for new users' },
    // -- 注册页 --
    'register_title':           { 'zh-CN': '注册激活码', 'en': 'Register Activation Code' },
    'generating_code':          { 'zh-CN': '正在生成激活码...', 'en': 'Generating code...' },
    'save_code_hint':           { 'zh-CN': '请保存好此激活码，点击注册后生效并绑定当前设备', 'en': 'Save this code. It will be activated and bound to this device after registration.' },
    'copy_btn':                 { 'zh-CN': '复制', 'en': 'Copy' },
    'copied_btn':               { 'zh-CN': '已复制', 'en': 'Copied' },
    'reg_pwd_placeholder':      { 'zh-CN': '设置密码（至少6位，含大小写英文）', 'en': 'Password (min 6 chars, upper & lower case)' },
    'confirm_pwd_placeholder':  { 'zh-CN': '确认密码', 'en': 'Confirm Password' },
    'confirm_register_btn':     { 'zh-CN': '确定激活码', 'en': 'Confirm Code' },
    'has_code_back':            { 'zh-CN': '已有激活码？返回进入', 'en': 'Already have a code? Back to login' },
    // -- 忘记密码 --
    'forgot_title':             { 'zh-CN': '忘记密码', 'en': 'Forgot Password' },
    'forgot_code_placeholder':  { 'zh-CN': '输入你的激活码', 'en': 'Enter your activation code' },
    'submit_apply_btn':         { 'zh-CN': '提交申请', 'en': 'Submit Request' },
    'back_to_login':            { 'zh-CN': '返回登录', 'en': 'Back to Login' },
    // -- 重置密码 --
    'reset_pwd_title':          { 'zh-CN': '设置新密码', 'en': 'Set New Password' },
    'new_pwd_placeholder':      { 'zh-CN': '新密码（至少6位，含大小写英文）', 'en': 'New password (min 6 chars, upper & lower case)' },
    'confirm_new_pwd_placeholder': { 'zh-CN': '确认新密码', 'en': 'Confirm New Password' },
    'confirm_reset_btn':        { 'zh-CN': '确认重置', 'en': 'Confirm Reset' },
    // -- 过期续期（内嵌） --
    'expired_msg':              { 'zh-CN': '您的使用期限已到期，请使用激活码续期或联系管理员。', 'en': 'Your subscription has expired. Please renew with an activation code or contact the admin.' },
    'activate_code_placeholder': { 'zh-CN': '请输入激活码', 'en': 'Enter activation code' },
    'activate_renew_btn':       { 'zh-CN': '激活续期', 'en': 'Renew' },
    // -- 快速登录 --
    'logging_in_as':            { 'zh-CN': '正在登录', 'en': 'Logging in as' },
    'quick_pwd_placeholder':    { 'zh-CN': '请输入密码', 'en': 'Enter password' },
    'quick_login_btn':          { 'zh-CN': '登 录', 'en': 'Login' },
    'use_other_code':           { 'zh-CN': '使用其他激活码', 'en': 'Use another code' },
    // -- 自动登录 --
    'auto_logging':             { 'zh-CN': '正在自动登录...', 'en': 'Auto logging in...' },
    'auto_login_failed':        { 'zh-CN': '自动登录失败', 'en': 'Auto login failed' },
    'manual_login_btn':         { 'zh-CN': '手动登录', 'en': 'Manual Login' },
    // -- 注册成功弹窗 --
    'reg_success_title':        { 'zh-CN': '注册成功！', 'en': 'Registration Successful!' },
    'reg_success_hint':         { 'zh-CN': '请务必保存以下信息，丢失将无法找回', 'en': 'Please save the following information. It cannot be recovered if lost.' },
    'code_label':               { 'zh-CN': '激活码（登录账号）', 'en': 'Activation Code (Login Account)' },
    'pwd_label':                { 'zh-CN': '登录密码', 'en': 'Login Password' },
    'show_btn':                 { 'zh-CN': '显示', 'en': 'Show' },
    'hide_btn':                 { 'zh-CN': '隐藏', 'en': 'Hide' },
    'reg_warning':              { 'zh-CN': '⚠ 建议截图保存或记在安全的地方，忘记密码需联系管理员重置', 'en': '⚠ Take a screenshot or save it somewhere safe. Contact admin to reset if forgotten.' },
    'saved_enter_btn':          { 'zh-CN': '我已保存，进入软件', 'en': "I've saved it, Enter" },
    // -- 激活码续期弹窗 --
    'activate_dialog_title':    { 'zh-CN': '🔑 输入激活码', 'en': '🔑 Enter Activation Code' },
    'activate_dialog_desc':     { 'zh-CN': '输入激活码可延长使用期限', 'en': 'Enter a code to extend your subscription' },
    'activate_dialog_cancel':   { 'zh-CN': '取消', 'en': 'Cancel' },
    'activate_dialog_submit':   { 'zh-CN': '激活', 'en': 'Activate' },
    'activating_btn':           { 'zh-CN': '激活中...', 'en': 'Activating...' },
    // -- 协议弹窗 --
    'agreement_title':          { 'zh-CN': '用户服务与风险告知协议', 'en': 'Terms of Service & Risk Disclosure' },
    // -- 错误/提示消息 --
    'err_network_grace':        { 'zh-CN': '网络已断开超过宽限期，请检查网络连接', 'en': 'Network disconnected beyond grace period. Please check your connection.' },
    'err_network_banner':       { 'zh-CN': '⚠ 网络连接中断，宽限期剩余约 ', 'en': '⚠ Network disconnected, grace period remaining ~ ' },
    'err_banner_unit':          { 'zh-CN': ' 分钟，请尽快恢复网络', 'en': ' minutes, please reconnect ASAP' },
    'err_input_code':           { 'zh-CN': '请输入激活码', 'en': 'Please enter activation code' },
    'err_input_pwd':            { 'zh-CN': '请输入密码', 'en': 'Please enter password' },
    'err_agree_terms':          { 'zh-CN': '请先阅读并同意《用户服务与风险告知协议》', 'en': 'Please read and agree to the Terms of Service first' },
    'err_login_failed':         { 'zh-CN': '登录失败，请检查密码', 'en': 'Login failed. Please check your password.' },
    'err_login_failed2':        { 'zh-CN': '登录失败', 'en': 'Login failed' },
    'err_code_not_ready':       { 'zh-CN': '激活码尚未生成，请稍候', 'en': 'Code not generated yet. Please wait.' },
    'err_pwd_mismatch':         { 'zh-CN': '两次密码不一致', 'en': 'Passwords do not match' },
    'err_pwd_too_short':        { 'zh-CN': '密码至少6位', 'en': 'Password must be at least 6 characters' },
    'err_pwd_case':             { 'zh-CN': '密码必须包含大写和小写英文字母', 'en': 'Password must contain both upper and lower case letters' },
    'err_register_failed':      { 'zh-CN': '注册失败', 'en': 'Registration failed' },
    'err_submit_failed':        { 'zh-CN': '提交失败', 'en': 'Submission failed' },
    'err_network':              { 'zh-CN': '网络错误', 'en': 'Network error' },
    'err_code_lost':            { 'zh-CN': '激活码丢失，请返回重新提交申请', 'en': 'Activation code lost. Please go back and resubmit.' },
    'err_reset_failed':         { 'zh-CN': '重置失败', 'en': 'Reset failed' },
    'err_env_init':             { 'zh-CN': '环境初始化失败，请重启软件后重试', 'en': 'Environment initialization failed. Please restart the app.' },
    'err_sms_not_supported':    { 'zh-CN': '当前版本不支持短信验证码注册，请使用激活码注册', 'en': 'SMS registration is not supported. Please use activation code registration.' },
    'err_input_activate_code':  { 'zh-CN': '请输入激活码', 'en': 'Please enter activation code' },
    'err_expired_renew':        { 'zh-CN': '使用期限已到期，请使用激活码续期', 'en': 'Subscription expired. Please renew with activation code.' },
    'err_login_expired_renew':  { 'zh-CN': '登录状态已失效，请先重新登录，再使用激活码续期', 'en': 'Session expired. Please log in again before renewing.' },
    'msg_apply_submitted':      { 'zh-CN': '申请已提交！请联系管理员审批。', 'en': 'Request submitted! Please wait for admin approval.' },
    'msg_apply_submitted2':     { 'zh-CN': '管理员审批通过后可设置新密码。', 'en': 'You can set a new password after admin approval.' },
    'msg_admin_approved':       { 'zh-CN': '管理员已审批通过！请设置新密码', 'en': 'Admin approved! Please set a new password.' },
    'msg_pwd_reset_ok':         { 'zh-CN': '密码重置成功！请使用新密码登录', 'en': 'Password reset! Please login with new password.' },
    'msg_activate_success':     { 'zh-CN': '激活成功！', 'en': 'Activated!' },
    'msg_activate_failed':      { 'zh-CN': '激活失败', 'en': 'Activation failed' },
    'msg_network_retry':        { 'zh-CN': '网络错误，请重试', 'en': 'Network error. Please retry.' },
    'msg_network_check':        { 'zh-CN': '网络错误，请检查连接', 'en': 'Network error. Please check connection.' },
    'msg_online':               { 'zh-CN': '✅ 已上线 — 设备验证通过', 'en': '✅ Online — Device verified' },
    'msg_offline':              { 'zh-CN': '🔴 已离线', 'en': '🔴 Offline' },
    'msg_processing':           { 'zh-CN': '处理中...', 'en': 'Processing...' },
    'msg_fetch_failed':         { 'zh-CN': '获取失败，请重试', 'en': 'Failed to fetch. Please retry.' },
    // -- 心跳/授权校验错误 --
    'err_sms_not_supported':    { 'zh-CN': '当前版本不支持短信验证码注册，请使用激活码注册', 'en': 'SMS registration not supported. Please use activation code registration.' },
    'err_expired_renew2':       { 'zh-CN': '登录状态已失效，请先重新登录，再使用激活码续期', 'en': 'Session expired. Please log in again before renewing.' },
    'err_forced_offline':       { 'zh-CN': '管理员已将您强制下线，请重新登录', 'en': 'You have been forced offline by admin. Please log in again.' },
    'err_auth_server':          { 'zh-CN': '无法连接授权服务器，请检查网络', 'en': 'Cannot connect to auth server. Please check network.' },
    'err_no_network':           { 'zh-CN': '无法连接网络，请检查网络后重试', 'en': 'Cannot connect to network. Please check and retry.' },
    'err_verify_auth':          { 'zh-CN': '无法验证授权，请连接服务器后重试', 'en': 'Cannot verify authorization. Please connect to server and retry.' },
    'err_local_auth':           { 'zh-CN': '本地授权数据异常，请连接服务器重新验证', 'en': 'Local auth data error. Please connect to server to re-verify.' },
    'err_session_expired':      { 'zh-CN': '登录状态已失效，请重新登录', 'en': 'Session expired. Please log in again.' },
    'err_auth_not_started':     { 'zh-CN': '授权服务未启动，请通过 Electron 启动本程序', 'en': 'Auth service not started. Please launch via Electron.' },
    'err_no_network_time':      { 'zh-CN': '无法获取网络时间，请检查网络连接', 'en': 'Cannot get network time. Please check connection.' },
    'err_forced_offline2':      { 'zh-CN': '您已被强制下线', 'en': 'You have been forced offline.' },
    'err_auth_invalid':         { 'zh-CN': '授权已失效', 'en': 'Authorization expired.' },
    // -- 中英文切换按钮 --
    'lang_switch':              { 'zh-CN': 'EN', 'en': '中文' },
  };

  function _authT(key) {
    var entry = _authDict[key];
    if (!entry) return key;
    return entry[_authLang] || entry['zh-CN'] || key;
  }

  function _setAuthLang(lang) {
    _authLang = (lang === 'en') ? 'en' : 'zh-CN';
    localStorage.setItem('linyuanclaw_auth_lang', _authLang);
    // 同步主界面语言偏好
    localStorage.setItem('linyuanclaw_lang', _authLang);
    // 重新渲染登录界面
    createLoginOverlay();
  }
  // 暴露语言切换到全局
  window.__setAuthLang = _setAuthLang;
  window.__getAuthLang = function() { return _authLang; };

  // ========== 配置 ==========
  // AUTH_SERVER 已移至 Python 后端 auth_proxy.py（受 Cython 保护，前端不再持有）
  const LOCAL_TOKEN_KEY = 'linyuanclaw_user_token';
  const LOCAL_USER_KEY = 'linyuanclaw_user_info';
  const LOCAL_MACHINE_KEY = 'linyuanclaw_machine_id';
  const LOCAL_LAST_PWD_TIME = 'linyuanclaw_last_pwd_time';  // 最后一次手动输密码的时间
  const LOCAL_SAVED_MACHINE_FOR_TOKEN = 'linyuanclaw_token_machine';  // 登录时的 machine_id
  const LOCAL_LAST_PHONE = 'linyuanclaw_last_phone';  // 上次登录的手机号（退出不清除）
  const LOCAL_TIME_ANCHOR = 'linyuanclaw_time_anchor';  // 时间锚点（上次同步的 server+local 时间对）
  const HEARTBEAT_INTERVAL_MS = 60000;  // 基础心跳间隔 60 秒（实际间隔由服务器配置 _serverHeartbeatIntervalMs 决定）
  let _serverHeartbeatIntervalMs = HEARTBEAT_INTERVAL_MS;  // 服务器配置的间隔（毫秒），登录/心跳时从服务器获取
  const DEFAULT_FORCE_RELOGIN_DAYS = 7;  // 默认 7 天必须重新输一次密码
  const LOCAL_LAST_ONLINE_CHECK = 'linyuanclaw_last_online_check';  // 最后一次成功联网校时
  const LOCAL_AUDIT_LOG = 'linyuanclaw_audit_log';  // 时间审计日志
  const LOCAL_LICENSE_SIG = 'linyuanclaw_license_sig';  // 本地授权缓存签名
  const GRACE_PERIOD_MS = 2 * 60 * 1000;  // 宽限期 2 分钟（断网后允许继续使用）

  // ========== 强制服务器连接模式 ==========
  let _requireServerConnection = false;  // 是否必须连接服务器才能使用

  // ========== 时间校准系统 ==========
  // 核心逻辑：
  //   1. 强制连接模式（开关 ON）：必须连服务器，用服务器时间
  //   2. 非强制模式（开关 OFF）：不需要连服务器，但必须联网，通过公共网络获取北京时间
  //   3. 每次同步时持久化时间锚点到 localStorage，下次启动可估算
  let _serverTimeOffsetMs = 0;  // 服务器时间 - 本地时间（毫秒）

  /** 记录时间偏移量 + 持久化锚点（来自服务器或公共时间API） */
  function _syncServerTime(serverTimeStr) {
    if (!serverTimeStr) return;
    try {
      const serverTime = new Date(serverTimeStr).getTime();
      if (isNaN(serverTime)) return;
      const localTime = Date.now();
      _serverTimeOffsetMs = serverTime - localTime;

      // 持久化时间锚点，下次启动时可用
      localStorage.setItem(LOCAL_TIME_ANCHOR, JSON.stringify({
        server_ts: serverTime,
        local_ts: localTime,
      }));

      // 记录最后一次成功联网校时（宽限期基准）
      localStorage.setItem(LOCAL_LAST_ONLINE_CHECK, String(serverTime));

      // 审计日志：记录校时事件
      _appendAuditLog('time_sync', { offset: _serverTimeOffsetMs, server_time: serverTimeStr });

      console.log('[Auth] Time synced, offset:', _serverTimeOffsetMs, 'ms');
    } catch (e) {
      console.warn('[Auth] Failed to sync time:', e);
    }
  }

  /** 通过持久化的锚点估算当前时间（启动时、联网前使用） */
  function _estimateServerTime() {
    try {
      const raw = localStorage.getItem(LOCAL_TIME_ANCHOR);
      if (!raw) return Date.now();
      const anchor = JSON.parse(raw);
      if (!anchor.server_ts || !anchor.local_ts) return Date.now();
      const elapsedLocal = Date.now() - anchor.local_ts;
      const estimated = anchor.server_ts + Math.max(0, elapsedLocal);
      return estimated;
    } catch (e) {
      return Date.now();
    }
  }

  /** 获取校准后的当前时间戳 */
  function getServerTime() {
    if (_serverTimeOffsetMs !== 0) {
      return Date.now() + _serverTimeOffsetMs;
    }
    return _estimateServerTime();
  }

  /**
   * 通过公共网络获取中国北京时间（非强制模式下服务器不可达时的备选方案）
   * 多时间源冗余：依次尝试多个公共API，第一个成功就返回
   * @returns {string|null} ISO 格式时间字符串，失败返回 null
   */
  async function _fetchPublicBeijingTime() {
    const sources = [
      {
        url: 'http://quan.suning.com/getSysTime.do',
        parse: (data) => {
          // 苏宁返回: {"sysTime2":"2026-04-21 15:29:38","sysTime1":"20260421152938"}
          if (data && data.sysTime2) {
            return new Date(data.sysTime2.replace(' ', 'T')).toISOString();
          }
          return null;
        }
      },
      {
        url: 'https://worldtimeapi.org/api/timezone/Asia/Shanghai',
        parse: (data) => {
          // worldtimeapi 返回: {"datetime":"2026-04-21T15:29:38.123456+08:00",...}
          if (data && data.datetime) {
            return new Date(data.datetime).toISOString();
          }
          return null;
        }
      },
      {
        url: 'https://timeapi.io/api/time/current/zone?timeZone=Asia/Shanghai',
        parse: (data) => {
          // timeapi.io 返回: {"year":2026,"month":4,"day":21,"hour":15,"minute":29,...}
          if (data && data.year && data.month && data.day) {
            const dt = new Date(data.year, data.month - 1, data.day, data.hour || 0, data.minute || 0, data.seconds || 0);
            return dt.toISOString();
          }
          return null;
        }
      },
    ];

    for (const src of sources) {
      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 5000);
        const res = await fetch(src.url, {
          signal: controller.signal,
          cache: 'no-store',
        });
        clearTimeout(timeoutId);
        const data = await res.json();
        const timeStr = src.parse(data);
        if (timeStr) {
          console.log('[Auth] Public Beijing time fetched from:', src.url);
          return timeStr;
        }
      } catch (e) {
        console.warn('[Auth] Public time source failed:', src.url, e.message);
      }
    }
    return null;
  }

  // ========== 宽限期（Grace Period）==========

  /**
   * 检查是否在宽限期内（断网后允许继续使用一段时间）
   * @returns {boolean} true=在宽限期内可继续使用, false=宽限期已过
   */
  function _isWithinGracePeriod() {
    const lastCheck = localStorage.getItem(LOCAL_LAST_ONLINE_CHECK);
    if (!lastCheck) return false;
    const lastCheckTime = parseInt(lastCheck, 10);
    if (isNaN(lastCheckTime)) return false;
    const now = _estimateServerTime();
    const elapsed = now - lastCheckTime;
    const withinGrace = elapsed < GRACE_PERIOD_MS;
    if (withinGrace) {
      const remainMin = Math.ceil((GRACE_PERIOD_MS - elapsed) / 60000);
      console.log('[Auth] Within grace period, remaining:', remainMin, 'min');
    }
    return withinGrace;
  }

  /**
   * 显示宽限期提示条（顶部黄色提示）
   */
  function _showGracePeriodBanner() {
    if (document.getElementById('auth-grace-banner')) return;
    const lastCheck = localStorage.getItem(LOCAL_LAST_ONLINE_CHECK);
    if (!lastCheck) return;
    const elapsed = _estimateServerTime() - parseInt(lastCheck, 10);
    const remainMin = Math.max(0, Math.ceil((GRACE_PERIOD_MS - elapsed) / 60000));

    const banner = document.createElement('div');
    banner.id = 'auth-grace-banner';
    banner.style.cssText = `
      position: fixed; top: 0; left: 0; right: 0; z-index: 999990;
      background: linear-gradient(135deg, #f59e0b, #d97706);
      color: #fff; font-size: 13px; font-weight: 500;
      padding: 8px 16px; text-align: center;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
      box-shadow: 0 2px 8px rgba(0,0,0,0.2);
    `;
    banner.textContent = _authT('err_network_banner') + remainMin + _authT('err_banner_unit');
    document.body.appendChild(banner);

    // 每 5 秒更新剩余时间，让用户能感知到变化
    banner._updateTimer = setInterval(() => {
      const now = _estimateServerTime();
      const newElapsed = now - parseInt(lastCheck, 10);
      const newRemain = Math.max(0, Math.ceil((GRACE_PERIOD_MS - newElapsed) / 60000));
      banner.textContent = _authT('err_network_banner') + newRemain + _authT('err_banner_unit');
      if (newRemain <= 0) {
        clearInterval(banner._updateTimer);
        // 宽限期到了，触发拦截
        _onGracePeriodExpired();
      }
    }, 5000);
  }

  /** 移除宽限期提示条 */
  function _removeGracePeriodBanner() {
    const banner = document.getElementById('auth-grace-banner');
    if (banner) {
      if (banner._updateTimer) clearInterval(banner._updateTimer);
      banner.remove();
    }
  }

  /** 宽限期到期处理 */
  function _onGracePeriodExpired() {
    _removeGracePeriodBanner();
    stopHeartbeat();
    createLoginOverlay();
    showAuthError(_authT('err_network_grace'));
    _appendAuditLog('grace_expired', { message: '宽限期到期，软件被锁定' });
  }

  // ========== 审计日志 ==========

  /**
   * 追加一条审计日志（轻量级，只记录时间相关事件）
   * 最多保留最近 100 条，防止 localStorage 膨胀
   */
  function _appendAuditLog(event, detail) {
    try {
      const logs = JSON.parse(localStorage.getItem(LOCAL_AUDIT_LOG) || '[]');
      logs.push({
        ts: Date.now(),
        server_ts: getServerTime(),
        event: event,
        detail: detail || {},
      });
      // 只保留最近 100 条
      if (logs.length > 100) logs.splice(0, logs.length - 100);
      localStorage.setItem(LOCAL_AUDIT_LOG, JSON.stringify(logs));
    } catch (e) {
      console.warn('[Auth] Audit log write failed:', e);
    }
  }

  // ========== 本地缓存签名（防篡改）==========

  /**
   * 签名授权数据（调用后端 API，签名逻辑在 .pyd 中）
   * 后端使用 HMAC-SHA256，密钥从 _security_core 派生
   * @param {Object} data - 授权数据
   * @returns {Promise<string>} 签名值
   */
  function _signLicenseDataAsync(data) {
    const payload = JSON.stringify({
      expire_at: data.expire_at || '',
      phone: data.phone || '',
      is_valid: data.is_valid || false,
    });
    return fetch('/api/auth/sign-license', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ payload: payload }),
    })
    .then(r => r.ok ? r.json() : { signature: '' })
    .then(d => d.signature || '')
    .catch(() => '');
  }

  /**
   * 同步签名（后端 API 不可用时回退到本地轻量签名，仅用于兼容）
   * 正常情况不应走到这里，所有签名都应走后端
   */
  function _signLicenseDataFallback(data) {
    const key = getMachineId() || 'fallback';
    const payload = JSON.stringify({
      expire_at: data.expire_at || '',
      phone: data.phone || '',
      is_valid: data.is_valid || false,
    });
    let hash = 0;
    const str = key + '|' + payload + '|lc2';
    for (let i = 0; i < str.length; i++) {
      const c = str.charCodeAt(i);
      hash = ((hash << 5) - hash) + c;
      hash |= 0;
    }
    return Math.abs(hash).toString(36);
  }

  /** 保存授权数据时同时写入签名（异步） */
  function _saveLicenseWithSignature(data) {
    _signLicenseDataAsync(data).then(sig => {
      if (sig) localStorage.setItem(LOCAL_LICENSE_SIG, sig);
    });
  }

  /** 验证本地缓存的授权数据签名是否有效（异步） */
  function _verifyLicenseSignature(data) {
    return _signLicenseDataAsync(data).then(currentSig => {
      if (!currentSig) return true; // 后端不可用时不阻塞
      const savedSig = localStorage.getItem(LOCAL_LICENSE_SIG);
      if (!savedSig) return false;
      return savedSig === currentSig;
    });
  }

  // ========== 动态心跳频率 ==========

  const HEARTBEAT_NORMAL_MS = 60000;       // 正常：60 秒
  const HEARTBEAT_EXPIRING_MS = 5 * 60000; // 即将过期（<24h）：5 分钟 — 不需要太频繁
  const HEARTBEAT_RECOVERY_MS = 5000;      // 刚恢复网络：5 秒后立即心跳

  let _currentHeartbeatInterval = HEARTBEAT_NORMAL_MS;

  /**
   * 根据授权状态动态调整心跳频率
   * @param {number} remainingDays 剩余天数
   */
  function _adjustHeartbeatInterval(remainingDays) {
    // 只在即将到期（≤1天）时缩短心跳间隔，加快到期检测
    // 否则保持当前间隔（由服务器配置决定，不覆盖）
    if (remainingDays !== undefined && remainingDays <= 1) {
      const shortInterval = 5 * 60 * 1000;  // 到期前1天：5分钟一次
      if (shortInterval !== _currentHeartbeatInterval && heartbeatTimer) {
        console.log('[Auth] Expiring soon, heartbeat interval shortened to 5 min');
        _currentHeartbeatInterval = shortInterval;
        clearInterval(heartbeatTimer);
        heartbeatTimer = setInterval(() => {
          if (heartbeatRunning) doHeartbeat();
        }, _currentHeartbeatInterval);
      }
    }
    // 注意：不修改 _currentHeartbeatInterval 为默认值，保留服务器配置的间隔
  }

  /**
   * 确保时间已校准：先尝试服务器，非强制模式下回退到公共时间API
   * @returns {boolean} 是否成功获取到网络时间
   */
  async function _ensureTimeSynced() {
    // 如果已经通过服务器校准过，直接返回
    if (_serverTimeOffsetMs !== 0) return true;

    // 尝试从服务器获取时间
    try {
      const res = await apiGet('/api/user/auto_login_policy');
      if (res && res.code === 0 && res.data && res.data.server_time) {
        _syncServerTime(res.data.server_time);
        console.log('[Auth] Time synced from auth server');
        return true;
      }
    } catch (e) {
      console.warn('[Auth] Auth server unreachable for time sync');
    }

    // 非强制模式：回退到公共北京时间API
    if (!_requireServerConnection) {
      const publicTime = await _fetchPublicBeijingTime();
      if (publicTime) {
        _syncServerTime(publicTime);
        console.log('[Auth] Time synced from public API (Beijing time)');
        return true;
      }
    }

    return false;
  }

  // ========== Machine ID（系统硬件指纹）==========

  let _cachedHardwareId = null;     // 内存缓存：从后端拿到的真实硬件指纹（后台更新）
  let _realHardwareVerified = false; // 真实指纹是否已通过后端验证
  let _hwRefreshing = false;         // 防止后台刷新重复触发

  /**
   * 获取系统硬件指纹（异步，从本地 Python 后端读取真实硬件信息）
   * 重装系统不变，基于主板序列号+CPU ID+硬盘序列号+MAC地址的 SHA-256 哈希
   * @returns {Promise<string>} 32 位硬件指纹
   */
  async function _fetchHardwareId() {
    if (_cachedHardwareId) return _cachedHardwareId;

    // 重试机制：Python 后端可能还没完全启动，最多重试 4 次（共约 12 秒）
    const MAX_RETRIES = 4;
    const RETRY_DELAY_MS = 1000;   // 每次重试间隔 1 秒
    const FETCH_TIMEOUT_MS = 3000;  // 单次请求超时 3 秒

    for (let attempt = 0; attempt < MAX_RETRIES; attempt++) {
      try {
        const res = await fetch(LOCAL_BACKEND + '/api/hardware_id', {
          method: 'GET',
          headers: { 'Content-Type': 'application/json' },
          signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
        });
        const data = await res.json();
        if (data && data.code === 0 && data.data && data.data.hardware_id) {
          _cachedHardwareId = data.data.hardware_id;
          console.log('[Auth] Hardware ID fetched from local backend (attempt ' + (attempt + 1) + '):', _cachedHardwareId);
          return _cachedHardwareId;
        }
      } catch (e) {
        // 最后一次不再打印 warning，直接走 fallback
        if (attempt < MAX_RETRIES - 1) {
          console.warn('[Auth] fetch hardware_id failed (attempt ' + (attempt + 1) + '/' + MAX_RETRIES + '), retrying...', e.message || e);
        }
      }

      // 不是最后一次就等一下再试
      if (attempt < MAX_RETRIES - 1) {
        await new Promise(function(resolve) { setTimeout(resolve, RETRY_DELAY_MS); });
      }
    }

    // 所有重试都失败了，返回 null（不做 Canvas 随机兜底，避免随机指纹污染设备绑定）
    console.warn('[Auth] All retries failed for hardware_id, returning null');
    _cachedHardwareId = null;
    return null;
  }

  /**
   * 获取 Machine ID（同步，兼容旧调用）
   * 优先从 localStorage 读取已缓存的真实硬件指纹
   * 没有缓存则返回空字符串（不再生成随机 Canvas 指纹），后台异步获取真实指纹
   */
  function getMachineId() {
    const mid = localStorage.getItem(LOCAL_MACHINE_KEY);
    if (mid) return mid;
    // 没有缓存时返回空，后台异步获取真实硬件指纹
    _fetchHardwareId().then(function(hwId) {
      if (hwId) {
        localStorage.setItem(LOCAL_MACHINE_KEY, hwId);
        _cachedHardwareId = hwId;
        console.log('[Auth] Real hardware ID fetched and cached:', hwId);
      }
    });
    return '';
  }

  /**
   * 获取 Machine ID 的异步版本（用于登录/注册等场景）
   * 有真实硬件指纹缓存直接用（不阻塞）
   * 无缓存时等待后端异步获取完成（最多15秒），确保登录/注册请求携带有效设备指纹
   */
  async function getMachineIdAsync() {
    const cached = localStorage.getItem(LOCAL_MACHINE_KEY);
    if (cached) {
      _refreshHardwareIdInBackground();
      return cached;
    }
    // 无缓存：必须等后端返回真实硬件指纹，否则远程服务端可能因缺少 device fingerprint 返回 422
    console.log('[Auth] No cached machine_id, waiting for hardware fingerprint...');
    const hwId = await _fetchHardwareId();
    if (hwId) {
      localStorage.setItem(LOCAL_MACHINE_KEY, hwId);
      console.log('[Auth] machine_id ready:', hwId);
      return hwId;
    }
    // 最终兜底：获取失败也返回空，让后端自行处理
    _refreshHardwareIdInBackground();
    return '';
  }

  /**
   * 获取经过验证的 Machine ID（心跳专用）
   * 优先用真实硬件指纹；未拿到则用缓存值；都没有则返回空
   */
  function getVerifiedMachineId() {
    if (_cachedHardwareId) return _cachedHardwareId;
    return localStorage.getItem(LOCAL_MACHINE_KEY) || '';
  }

  /**
   * 后台静默刷新硬件指纹
   * 拿到真实指纹后：
   * 1. 跟缓存对比
   * 2. 一致 → 标记验证通过
   * 3. 不一致 → 更新缓存，并立即触发一次心跳让服务端验证设备合法性
   *    服务端如果发现指纹跟 token 绑定的设备不匹配 → 返回 force_logout → 踢出重登
   */
  function _refreshHardwareIdInBackground() {
    if (_hwRefreshing) return;
    _hwRefreshing = true;
    _fetchHardwareId()
      .then(hwId => {
        if (!hwId) return;
        _cachedHardwareId = hwId;
        const old = localStorage.getItem(LOCAL_MACHINE_KEY);
        if (hwId !== old) {
          console.log('[Auth] Hardware ID updated: cached=' + old + ' → real=' + hwId);
          localStorage.setItem(LOCAL_MACHINE_KEY, hwId);
          // 指纹变了，立即做一次心跳验证（不等下一个心跳周期）
          // 服务端会检查真实指纹是否跟 token 绑定的设备匹配，不匹配就踢出
          console.log('[Auth] Fingerprint changed, triggering immediate heartbeat verification...');
          if (typeof doHeartbeat === 'function' && getToken()) {
            setTimeout(doHeartbeat, 500);  // 延迟 500ms 确保登录流程完成
          }
        }
        _realHardwareVerified = true;
      })
      .catch(() => {})
      .finally(() => { _hwRefreshing = false; });
  }
  function _generateCanvasMachineId() {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    ctx.textBaseline = 'top';
    ctx.font = '14px Arial';
    ctx.fillText('LinYuanClaw-FP', 2, 2);

    const raw = [
      canvas.toDataURL(),
      navigator.userAgent,
      screen.width + 'x' + screen.height,
      screen.colorDepth,
      new Date().getTimezoneOffset(),
      navigator.language || '',
      navigator.platform || '',
      navigator.hardwareConcurrency || '',
    ].join('|');

    // 简单哈希
    let hash = 0;
    for (let i = 0; i < raw.length; i++) {
      const c = raw.charCodeAt(i);
      hash = ((hash << 5) - hash) + c;
      hash |= 0;
    }
    // 补充随机部分保证唯一性
    const rand = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    const combined = Math.abs(hash).toString(36) + rand;
    return combined.slice(0, 32);
  }

  // ========== 工具函数 ==========

  function saveToken(token, userInfo) {
    localStorage.setItem(LOCAL_TOKEN_KEY, token);
    localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(userInfo));
    // 单独记住激活码，退出登录后仍保留
    if (userInfo && (userInfo.activation_code || userInfo.phone || userInfo.username)) {
      localStorage.setItem(LOCAL_LAST_PHONE, userInfo.activation_code || userInfo.phone || userInfo.username);
    }
  }

  /** 记录一次手动密码登录（由用户主动输入密码触发） */
  function markManualLogin() {
    // 使用服务器校准后的时间，而不是本地 Date.now()
    const now = getServerTime();
    localStorage.setItem(LOCAL_LAST_PWD_TIME, String(now));
    // 绑定当前设备到这个 token
    localStorage.setItem(LOCAL_SAVED_MACHINE_FOR_TOKEN, getMachineId());
    console.log('[Auth] Manual login marked at:', new Date(now).toISOString(), '(server-calibrated)');
  }

  /** 获取最后一次手动密码登录的时间戳 */
  function getLastManualLoginTime() {
    const v = localStorage.getItem(LOCAL_LAST_PWD_TIME);
    return v ? parseInt(v, 10) : 0;
  }

  /** 检查 token 是否绑定在当前设备上（换电脑会变） */
  function isTokenBoundToCurrentDevice() {
    const saved = localStorage.getItem(LOCAL_SAVED_MACHINE_FOR_TOKEN);
    if (!saved) return false;
    return saved === getMachineId();
  }

  function getToken() {
    return localStorage.getItem(LOCAL_TOKEN_KEY);
  }

  function getLastPhone() {
    return localStorage.getItem(LOCAL_LAST_PHONE) || '';
  }

  function getUserInfo() {
    try {
      return JSON.parse(localStorage.getItem(LOCAL_USER_KEY) || '{}');
    } catch { return {}; }
  }

  function clearAuth() {
    _appendAuditLog('logout', {});
    // 退出前通知后端保存当前用户配置并清空
    _notifyBackendLogout();
    // 显示离线提醒
    _showOfflineToast();
    localStorage.removeItem(LOCAL_TOKEN_KEY);
    localStorage.removeItem(LOCAL_USER_KEY);
    localStorage.removeItem(LOCAL_LAST_PWD_TIME);
    localStorage.removeItem(LOCAL_SAVED_MACHINE_FOR_TOKEN);
    localStorage.removeItem(LOCAL_LICENSE_SIG);
    // 不清除 machine_id，保持设备指纹稳定
    // 不清除 audit_log，保留审计记录
    // 不清除 last_online_check，保留宽限期基准
    stopHeartbeat();
  }

  // ========== 在线/离线状态 Toast 提示 ==========

  /**
   * 显示在线状态 toast（登录成功后）
   */
  function _showOnlineToast() {
    try {
      if (typeof window.showToast === 'function') {
        window.showToast(_authT('msg_online'), 'success');
      }
    } catch (e) {
      console.log('[Auth] Online notification sent');
    }
  }

  /**
   * 显示离线状态 toast（退出登录时）
   */
  function _showOfflineToast() {
    try {
      if (typeof window.showToast === 'function') {
        window.showToast(_authT('msg_offline'), 'error');
      }
    } catch (e) {
      console.log('[Auth] Offline notification sent');
    }
  }

  // origin 自动适配端口
  var LOCAL_BACKEND = window.location.origin;

  // 标记：是否已经通知过后端切换用户配置（防止重复调用）
  var _userSwitchDone = false;

  /**
   * 通知后端切换到当前登录用户的配置文件
   * @returns {Promise} 等待后端切换完成
   */
  function _notifyBackendUserSwitch() {
    if (_userSwitchDone) return Promise.resolve();
    try {
      const userInfo = getUserInfo();
      const userId = userInfo.activation_code || userInfo.phone || userInfo.username || '';
      if (!userId) return Promise.resolve();
      _userSwitchDone = true;
      return fetch(LOCAL_BACKEND + '/api/switch-user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId })
      }).catch(function(e) {
        _userSwitchDone = false;  // 失败了允许重试
        console.warn('[Auth] 通知后端切换用户配置失败:', e);
      });
    } catch (e) {
      console.warn('[Auth] _notifyBackendUserSwitch error:', e);
      return Promise.resolve();
    }
  }

  // 暴露给 boot() 使用，确保配置切换完成后再加载
  window.__authWaitUserSwitch = function() {
    return _notifyBackendUserSwitch();
  };

  /**
   * 通知后端用户已退出，保存配置并清空活动配置
   */
  function _notifyBackendLogout() {
    _userSwitchDone = false;  // 退出后重置标记，下次登录可以再切换
    try {
      fetch(LOCAL_BACKEND + '/api/logout-user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      }).catch(function(e) {
        console.warn('[Auth] 通知后端退出用户配置失败:', e);
      });
    } catch (e) {
      console.warn('[Auth] _notifyBackendLogout error:', e);
    }
  }

  // ========== UI ==========

  function createLoginOverlay() {
    // 移除已有的登录覆盖层
    const existing = document.getElementById('auth-login-overlay');
    if (existing) existing.remove();

    const lastCode = getLastPhone();  // 复用 localStorage key，存激活码
    const hasQuickLogin = lastCode && lastCode.length >= 6;

    const overlay = document.createElement('div');
    overlay.id = 'auth-login-overlay';
    overlay.innerHTML = `
      <div class="auth-login-container">
        <div class="auth-login-box">
          <div style="position:absolute;top:16px;left:16px;display:flex;align-items:center;gap:8px;">
            <button onclick="window.__setAuthLang(window.__getAuthLang()==='zh-CN'?'en':'zh-CN')" style="
              padding:4px 12px;border:1px solid rgba(255,255,255,0.15);border-radius:8px;
              background:rgba(255,255,255,0.06);color:rgba(255,255,255,0.6);font-size:12px;
              cursor:pointer;transition:all .2s;letter-spacing:0.5px;">${_authT('lang_switch')}</button>
          </div>
          <button class="auth-close-btn" id="auth-close-app-btn" title="${_authT('close_app')}">✕</button>
          <h1 class="auth-title">Lin渊Claw</h1>

          ${hasQuickLogin ? `
          <div id="auth-quick-login-area" style="margin-bottom:12px;">
            <div class="auth-quick-login-card" onclick="window.__quickLogin()">
              <div style="display:flex;align-items:center;gap:12px;">
                <div style="width:40px;height:40px;border-radius:50%;background:linear-gradient(135deg,#667eea,#764ba2);display:flex;align-items:center;justify-content:center;font-size:18px;flex-shrink:0;">🔑</div>
                <div style="text-align:left;">
                  <div style="color:#fff;font-size:15px;font-weight:600;font-family:monospace;">${_escHtml(lastCode)}</div>
                  <div style="color:rgba(255,255,255,0.4);font-size:12px;margin-top:2px;">${_authT('last_login_code')}</div>
                </div>
                <div style="margin-left:auto;color:rgba(255,255,255,0.5);font-size:13px;">${_authT('quick_login')}</div>
              </div>
            </div>
            <div style="display:flex;align-items:center;gap:12px;margin:10px 0 0;">
              <div style="flex:1;height:1px;background:rgba(255,255,255,0.1);"></div>
              <span style="color:rgba(255,255,255,0.3);font-size:12px;">${_authT('or')}</span>
              <div style="flex:1;height:1px;background:rgba(255,255,255,0.1);"></div>
            </div>
          </div>
          ` : '<div id="auth-quick-login-area" style="height:20px;"></div>'}

          <div id="auth-form-area" style="flex:1;display:flex;flex-direction:column;justify-content:center;align-items:stretch;overflow:hidden;">
            <!-- 登录表单（激活码 + 密码） -->
            <div id="auth-login-form" style="width:100%;display:flex;flex-direction:column;justify-content:space-evenly;height:100%;">
              <div class="auth-field">
                <input type="text" id="auth-phone" placeholder="${_authT('code_placeholder')}" maxlength="50" autocomplete="off" value="${hasQuickLogin ? lastCode : ''}" style="font-family:monospace;text-transform:uppercase;">
              </div>
              <div class="auth-field">
                <input type="password" id="auth-password" placeholder="${_authT('password_placeholder')}" maxlength="50" autocomplete="current-password">
              </div>
              <!-- 用户协议勾选 -->
              <div style="display:flex;align-items:center;justify-content:center;gap:6px;padding:0 4px;text-align:center;margin-top:38px;">
                <input type="checkbox" id="auth-agree-check" style="margin:0;width:14px;height:14px;accent-color:#6366f1;cursor:pointer;" onchange="window.__onAgreementChange(this.checked)">
                <label for="auth-agree-check" style="font-size:12px;color:rgba(255,255,255,0.45);line-height:1.5;cursor:pointer;text-align-last:justify;display:inline-block;">
                  ${_authT('agree_prefix')}<span onclick="event.stopPropagation();window.__showAgreement()" style="color:#818cf8;text-decoration:underline;cursor:pointer;">${_authT('agreement_link')}</span>
                </label>
              </div>
              <button class="auth-btn auth-btn-primary auth-btn-login" id="auth-login-btn" onclick="window.__authLogin()" style="margin-top:38px;">${_authT('enter_btn')}</button>
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <p class="auth-switch" onclick="window.__showForgotPassword()" style="cursor:pointer;color:rgba(255,255,255,0.4);font-size:13px;margin:0;">${_authT('forgot_pwd')}</p>
                <p class="auth-switch" onclick="window.__showRegister()" style="cursor:pointer;color:rgba(255,255,255,0.5);font-size:13px;margin:0;">${_authT('generate_code')}</p>
              </div>
              <p class="auth-footer">${_authT('use_code_enter')}</p>
              <p class="auth-footer" style="margin-top:4px;color:rgba(255,255,255,0.35);">${_authT('free_trial')}</p>
            </div>

            <!-- 注册表单（激活码自动生成 + 密码 + 确认密码） -->
            <div id="auth-register-form" style="display:none;width:100%;height:100%;flex-direction:column;justify-content:space-evenly;">
              <div style="font-size:15px;font-weight:600;color:rgba(255,255,255,0.8);">${_authT('register_title')}</div>
              <div class="auth-field">
                <div style="display:flex;align-items:center;gap:8px;">
                  <input type="text" id="auth-reg-code" readonly maxlength="50" autocomplete="off"
                    style="flex:1;font-family:monospace;text-transform:uppercase;font-size:13px;letter-spacing:0.5px;
                           color:#a5b4fc;background:rgba(99,102,241,0.08);border-color:rgba(99,102,241,0.25);cursor:default;">
                  <button id="auth-reg-copy-btn" onclick="window.__copyRegCode()" style="
                    flex-shrink:0;padding:11px 14px;border:1.5px solid rgba(99,102,241,0.3);border-radius:14px;
                    background:rgba(99,102,241,0.1);color:#a5b4fc;font-size:13px;cursor:pointer;
                    transition:all .2s;white-space:nowrap;">${_authT('copy_btn')}</button>
                </div>
                <div id="auth-reg-code-loading" style="text-align:center;padding:6px 0;">
                  <span class="auth-loading"></span>
                  <span style="color:rgba(255,255,255,0.5);font-size:12px;margin-left:6px;">${_authT('generating_code')}</span>
                </div>
                <div id="auth-reg-code-ready" style="display:none;">
                  <div style="font-size:11px;color:rgba(255,255,255,0.35);margin-top:4px;padding-left:2px;line-height:1.5;">
                    ${_authT('save_code_hint')}
                  </div>
                </div>
              </div>
              <div class="auth-field">
                <input type="password" id="auth-reg-password" placeholder="${_authT('reg_pwd_placeholder')}" maxlength="50" autocomplete="new-password">
              </div>
              <div class="auth-field">
                <input type="password" id="auth-reg-confirm" placeholder="${_authT('confirm_pwd_placeholder')}" maxlength="50" autocomplete="new-password">
              </div>
              <button class="auth-btn auth-btn-primary auth-btn-register" id="auth-register-btn" onclick="window.__authRegister()">${_authT('confirm_register_btn')}</button>
              <p class="auth-switch" onclick="window.__showLogin()">${_authT('has_code_back')}</p>
            </div>

            <!-- 忘记密码表单 -->
            <div id="auth-forgot-form" style="display:none;width:100%;height:100%;flex-direction:column;justify-content:space-evenly;">
              <div style="font-size:15px;font-weight:600;color:rgba(255,255,255,0.8);">${_authT('forgot_title')}</div>
              <div class="auth-field">
                <input type="text" id="auth-forgot-code" placeholder="${_authT('forgot_code_placeholder')}" maxlength="50" autocomplete="off" style="font-family:monospace;text-transform:uppercase;">
              </div>
              <button class="auth-btn auth-btn-primary" id="auth-forgot-btn" onclick="window.__requestPasswordReset()">${_authT('submit_apply_btn')}</button>
              <div id="auth-forgot-status" style="display:none;font-size:12px;color:rgba(255,255,255,0.5);text-align:center;line-height:1.6;"></div>
              <p class="auth-switch" onclick="window.__showLogin()">${_authT('back_to_login')}</p>
            </div>

            <!-- 重置密码表单（管理员审批通过后显示） -->
            <div id="auth-reset-form" style="display:none;width:100%;height:100%;flex-direction:column;justify-content:space-evenly;">
              <div style="font-size:15px;font-weight:600;color:rgba(255,255,255,0.8);">${_authT('reset_pwd_title')}</div>
              <div class="auth-field">
                <input type="password" id="auth-reset-new-password" placeholder="${_authT('new_pwd_placeholder')}" maxlength="50" autocomplete="new-password">
              </div>
              <div class="auth-field">
                <input type="password" id="auth-reset-confirm-password" placeholder="${_authT('confirm_new_pwd_placeholder')}" maxlength="50" autocomplete="new-password">
              </div>
              <button class="auth-btn auth-btn-primary" id="auth-reset-btn" onclick="window.__doResetPassword()">${_authT('confirm_reset_btn')}</button>
              <p class="auth-switch" onclick="window.__showLogin()">${_authT('back_to_login')}</p>
            </div>
          </div>

          <div id="auth-error" class="auth-error" style="display:none;"></div>
          <div id="auth-success" class="auth-success" style="display:none;"></div>

          <!-- 已过期提示 + 激活码续期表单 -->
          <div id="auth-expired-info" style="display:none;" class="auth-expired-info">
            <p>${_authT('expired_msg')}</p>
            <div id="auth-activate-section" style="display:none;margin-top:10px;">
              <div class="auth-field" style="margin-bottom:8px;">
                <input type="text" id="auth-activate-code" placeholder="${_authT('activate_code_placeholder')}" autocomplete="off" style="text-transform:uppercase;font-family:monospace;font-size:14px;letter-spacing:1px;">
              </div>
              <button class="auth-btn auth-btn-primary" id="auth-activate-btn" onclick="window.__doActivate()" style="width:100%;padding:10px;font-size:14px;">${_authT('activate_renew_btn')}</button>
            </div>
          </div>


        </div>
      </div>
    `;

    // 注入样式（只注入一次）
    ensureAuthStyles();
    document.body.appendChild(overlay);
    document.body.style.overflow = 'hidden';

    // 锁定窗口大小为 400×600（Electron 环境）
    if(window.electronAPI && window.electronAPI.lockWindow) window.electronAPI.lockWindow();

    // 关闭按钮：关闭程序
    const closeBtn = document.getElementById('auth-close-app-btn');
    if (closeBtn) {
      closeBtn.onclick = function() { _closeApp(); };
    }

    // 回车键绑定 + 自动聚焦
    const passwordInput = document.getElementById('auth-password');
    if (passwordInput) passwordInput.addEventListener('keydown', function(e) { if (e.key === 'Enter') window.__authLogin(); });
    const regConfirmInput = document.getElementById('auth-reg-confirm');
    if (regConfirmInput) regConfirmInput.addEventListener('keydown', function(e) { if (e.key === 'Enter') window.__authRegister(); });
    // 自动聚焦激活码输入框（延迟一帧确保 DOM 已渲染）
    requestAnimationFrame(() => {
      const codeInput = document.getElementById('auth-phone');
      if (codeInput) codeInput.focus();
    });
  }

  function showAuthError(msg) {
    const el = document.getElementById('auth-error');
    if (el) { el.textContent = msg; el.style.display = 'block'; }
    const successEl = document.getElementById('auth-success');
    if (successEl) successEl.style.display = 'none';
    setTimeout(() => { if (el) el.style.display = 'none'; }, 5000);
  }

  function showAuthSuccess(msg) {
    const el = document.getElementById('auth-success');
    if (el) { el.textContent = msg; el.style.display = 'block'; }
    const errorEl = document.getElementById('auth-error');
    if (errorEl) errorEl.style.display = 'none';
    setTimeout(() => { if (el) el.style.display = 'none'; }, 5000);
  }

  function removeLoginOverlay() {
    const overlay = document.getElementById('auth-login-overlay');
    if (overlay) overlay.remove();
    document.body.style.overflow = '';
    // 解锁窗口（Electron 环境）
    if(window.electronAPI && window.electronAPI.unlockWindow) window.electronAPI.unlockWindow();
    // 通知页面认证状态已变更（功能等级可能变化）
    window.dispatchEvent(new CustomEvent('auth-state-changed'));
  }

  /** 注入 auth 样式 */
  function ensureAuthStyles() {
    // 清除旧缓存确保最新样式生效
    const oldStyle = document.getElementById('auth-login-styles');
    if (oldStyle) oldStyle.remove();
    const style = document.createElement('style');
    style.id = 'auth-login-styles';
    style.textContent = `
      /* ===== 动态深空背景 ===== */
      #auth-login-overlay {
        position: fixed; inset: 0; z-index: 999999;
        background: #070b14;
        display: flex;
        align-items: center;
        justify-content: center;
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
        overflow: hidden;
        border-radius: 15px;
        -webkit-app-region: drag;
      }
      #auth-login-overlay::before {
        content: '';
        position: absolute;
        width: 420px; height: 420px;
        background: radial-gradient(circle, rgba(99,102,241,0.35) 0%, transparent 70%);
        top: -120px; left: -80px;
        animation: auth-glow1 8s ease-in-out infinite alternate;
        pointer-events: none;
      }
      #auth-login-overlay::after {
        content: '';
        position: absolute;
        width: 350px; height: 350px;
        background: radial-gradient(circle, rgba(14,165,233,0.3) 0%, transparent 70%);
        bottom: -100px; right: -60px;
        animation: auth-glow2 10s ease-in-out infinite alternate;
        pointer-events: none;
      }
      @keyframes auth-glow1 {
        0% { transform: translate(0, 0) scale(1); opacity: 0.7; }
        100% { transform: translate(30px, 20px) scale(1.15); opacity: 1; }
      }
      @keyframes auth-glow2 {
        0% { transform: translate(0, 0) scale(1); opacity: 0.6; }
        100% { transform: translate(-20px, -30px) scale(1.2); opacity: 0.9; }
      }

      #auth-login-overlay button,
      #auth-login-overlay input,
      #auth-login-overlay a,
      #auth-login-overlay p,
      #auth-login-overlay [onclick],
      #auth-login-overlay .auth-quick-login-card {
        -webkit-app-region: no-drag;
      }

      /* ===== 玻璃卡片 ===== */
      .auth-login-container { text-align: center; width: 400px; max-width: 400px; height: 100%; max-height: 600px; padding: 12px; position: relative; z-index: 1; box-sizing: border-box; display: flex; flex-direction: column; }
      .auth-login-box {
        background: rgba(255,255,255,0.04);
        backdrop-filter: blur(24px) saturate(180%);
        -webkit-backdrop-filter: blur(24px) saturate(180%);
        border: 1px solid rgba(255,255,255,0.08);
        border-radius: 24px;
        padding: 32px 34px 24px 34px;
        color: #fff;
        flex: 1;
        position: relative;
        display: flex;
        flex-direction: column;
        box-shadow:
          0 0 0 1px rgba(255,255,255,0.05) inset,
          0 20px 60px -10px rgba(0,0,0,0.5),
          0 0 80px -20px rgba(99,102,241,0.15);
        overflow: hidden;
      }

      /* ===== 关闭按钮 ===== */
      .auth-close-btn {
        position: absolute; top: 12px; right: 12px; z-index: 10;
        width: 32px; height: 32px; border: none; border-radius: 50%;
        background: rgba(255,255,255,0.06); color: rgba(255,255,255,0.35);
        font-size: 18px; cursor: pointer; display: flex; align-items: center;
        justify-content: center; transition: all 0.2s; line-height: 1;
      }
      .auth-close-btn:hover { background: rgba(239,68,68,0.2); color: #fca5a5; }

      /* ===== 标题 ===== */
      .auth-title {
        font-size: 26px; font-weight: 700; margin-bottom: 4px;
        background: linear-gradient(135deg, #e0e7ff 0%, #c4b5fd 40%, #93c5fd 100%);
        -webkit-background-clip: text; -webkit-text-fill-color: transparent;
        background-clip: text;
        letter-spacing: 1px;
      }
      .auth-subtitle { font-size: 12px; color: rgba(255,255,255,0.45); margin-bottom: 22px; letter-spacing: 0.5px; }

      /* ===== 输入框 ===== */
      .auth-field { margin-bottom: 0; position: relative; }
      .auth-field input {
        width: 100%; padding: 11px 16px;
        border: 1.5px solid rgba(255,255,255,0.08);
        border-radius: 14px;
        background: rgba(255,255,255,0.05);
        color: #fff; font-size: 15px;
        outline: none; transition: all .3s;
        backdrop-filter: blur(4px);
        box-sizing: border-box;
      }
      .auth-field input:focus {
        border-color: rgba(99,102,241,0.6);
        background: rgba(255,255,255,0.08);
        box-shadow: 0 0 0 3px rgba(99,102,241,0.12), 0 0 24px -4px rgba(99,102,241,0.2);
        transform: translateY(-1px);
      }
      .auth-field input::placeholder { color: rgba(255,255,255,0.3); }

      /* ===== 短信验证码 ===== */
      .auth-sms-field { display: flex; gap: 10px; }
      .auth-sms-field input { flex: 1; }
      .auth-sms-btn {
        flex-shrink: 0; padding: 15px 14px;
        border: 1.5px solid rgba(99,102,241,0.3);
        border-radius: 12px;
        background: rgba(99,102,241,0.1);
        color: #a5b4fc;
        font-size: 14px; font-weight: 500;
        cursor: pointer; white-space: nowrap; transition: all .2s;
      }
      .auth-sms-btn:hover { background: rgba(99,102,241,0.18); border-color: rgba(99,102,241,0.5); }
      .auth-sms-btn:disabled { opacity: 0.35; cursor: not-allowed; color: rgba(255,255,255,0.4); }

      /* ===== 按钮 ===== */
      .auth-btn {
        width: 100%; padding: 15px; border: none; border-radius: 14px;
        font-size: 15px; font-weight: 600; cursor: pointer;
        transition: all .3s; margin-top: 0;
      }
      .auth-btn-login {
        padding: 14px;
        border-radius: 16px;
        font-size: 18px;
        font-weight: 700;
        letter-spacing: 4px;
        background: linear-gradient(135deg, #6366f1, #8b5cf6, #3b82f6);
        background-size: 200% 200%;
        animation: auth-btnShimmer 4s ease infinite;
        color: #fff;
        box-shadow: 0 6px 28px -4px rgba(99,102,241,0.5);
      }
      .auth-btn-login:hover { transform: translateY(-2px); box-shadow: 0 10px 36px -4px rgba(99,102,241,0.6); }
      .auth-btn-login:active { transform: translateY(0) scale(0.98); }
      .auth-btn-primary {
        background: linear-gradient(135deg, #6366f1, #8b5cf6, #3b82f6);
        background-size: 200% 200%;
        animation: auth-btnShimmer 4s ease infinite;
        color: #fff;
        box-shadow: 0 4px 20px -4px rgba(99,102,241,0.4);
      }
      .auth-btn-primary:hover { transform: translateY(-1px); box-shadow: 0 8px 30px -4px rgba(99,102,241,0.5); }
      .auth-btn-primary:active { transform: translateY(0); }
      .auth-btn-primary:disabled { opacity: 0.45; cursor: not-allowed; transform: none; box-shadow: none; }
      @keyframes auth-btnShimmer {
        0%, 100% { background-position: 0% 50%; }
        50% { background-position: 100% 50%; }
      }

      /* ===== 提示信息 ===== */
      .auth-error { color: #fca5a5; font-size: 13px; margin-top: 12px; text-align: center; }
      .auth-success { color: #4ade80; font-size: 13px; margin-top: 12px; text-align: center; }

      /* ===== 切换链接 ===== */
      .auth-switch { color: rgba(255,255,255,0.35); font-size: 13px; cursor: pointer; transition: all .2s; }
      .auth-switch:hover { color: rgba(165,180,252,0.9); }

      /* ===== 过期提示 ===== */
      .auth-expired-info {
        margin-top: 12px; padding: 10px;
        background: rgba(239,68,68,0.1);
        border-radius: 10px; border: 1px solid rgba(239,68,68,0.2);
      }
      .auth-expired-info p { color: #fca5a5; font-size: 13px; }
      .auth-expired-title { color: #fca5a5; font-size: 15px; font-weight: 600; margin-bottom: 14px; }

      /* ===== 底部 ===== */
      .auth-footer { color: rgba(255,255,255,0.2); font-size: 12px; }

      /* ===== 加载动画 ===== */
      .auth-loading {
        display: inline-block; width: 16px; height: 16px;
        border: 2px solid rgba(255,255,255,0.2); border-top-color: #a5b4fc;
        border-radius: 50%; animation: auth-spin 0.6s linear infinite;
        margin-right: 6px; vertical-align: middle;
      }
      @keyframes auth-spin { to { transform: rotate(360deg); } }

      /* ===== 快捷登录卡片 ===== */
      .auth-quick-login-card {
        padding: 10px 14px;
        border: 1px solid rgba(255,255,255,0.08);
        border-radius: 14px;
        background: rgba(255,255,255,0.04);
        cursor: pointer; transition: all .25s;
      }
      .auth-quick-login-card:hover {
        background: rgba(99,102,241,0.08);
        border-color: rgba(99,102,241,0.3);
        box-shadow: 0 0 20px -5px rgba(99,102,241,0.2);
      }

    `;
    document.head.appendChild(style);
  }

  function addLogoutButton() {
    // 登录后不再在右下角添加按钮，账号信息面板已有退出/激活码/邀请码入口
    // 保留空函数以兼容旧调用
  }

  function _showLogoutDialog() {
    // 移除已有的弹窗
    const existing = document.getElementById('auth-logout-dialog');
    if (existing) existing.remove();

    const lastCode = getLastPhone();
    const hasLastCode = lastCode && lastCode.length >= 6;

    const overlay = document.createElement('div');
    overlay.id = 'auth-logout-dialog';
    overlay.style.cssText = `
      position: fixed; inset: 0; z-index: 999991;
      background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      animation: auth-fadeIn 0.2s ease;
      -webkit-app-region: no-drag;
    `;
    overlay.innerHTML = `
      <div style="
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        border: 1px solid rgba(255,255,255,0.1); border-radius: 16px;
        padding: 24px 28px; color: #fff; max-width: 380px; width: 90%;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
      ">
        <div style="font-size:18px;font-weight:600;margin-bottom:8px;">退出登录</div>
        <div style="font-size:14px;color:rgba(255,255,255,0.5);margin-bottom:20px;">确定要退出当前账号吗？</div>
        <div style="display:flex;flex-direction:column;gap:10px;">
          <button id="auth-logout-normal-btn" style="
            padding: 12px; border: none; border-radius: 10px;
            background: rgba(255,255,255,0.08); color: #fff; font-size: 14px;
            cursor: pointer; transition: background 0.2s; text-align: left;
          ">
            <div style="font-weight:600;">退出登录</div>
            <div style="font-size:12px;color:rgba(255,255,255,0.4);margin-top:2px;">保留账号记录，下次可一键登录</div>
          </button>
          ${hasLastCode ? `
          <button id="auth-logout-remove-btn" style="
            padding: 12px; border: 1px solid rgba(239,68,68,0.3); border-radius: 10px;
            background: rgba(239,68,68,0.08); color: #fca5a5; font-size: 14px;
            cursor: pointer; transition: background 0.2s; text-align: left;
          ">
            <div style="font-weight:600;">退出并移除账号</div>
            <div style="font-size:12px;color:rgba(252,165,165,0.5);margin-top:2px;">擦除激活码记录，下次需重新输入</div>
          </button>
          ` : ''}
          <button id="auth-logout-cancel-btn" style="
            padding: 10px; border: none; border-radius: 10px;
            background: transparent; color: rgba(255,255,255,0.4); font-size: 14px;
            cursor: pointer; transition: color 0.2s;
          ">取消</button>
        </div>
      </div>
    `;

    // 关闭
    const close = () => {
      overlay.style.opacity = '0';
      overlay.style.transition = 'opacity 0.2s';
      setTimeout(() => overlay.remove(), 200);
    };

    overlay.querySelector('#auth-logout-cancel-btn').onclick = close;

    overlay.querySelector('#auth-logout-normal-btn').onclick = function() {
      close();
      clearAuth();
      // 设置强制退出标记，防止 reload 后 auto-login
      sessionStorage.setItem('linyuanclaw_force_logout', '1');
      location.reload();
    };

    const removeBtn = overlay.querySelector('#auth-logout-remove-btn');
    if (removeBtn) {
      removeBtn.onclick = function() {
        close();
        clearAuth();
        // 额外擦除手机号记录
        localStorage.removeItem(LOCAL_LAST_PHONE);
        // 设置强制退出标记
        sessionStorage.setItem('linyuanclaw_force_logout', '1');
        location.reload();
      };
    }

    // 点击遮罩关闭
    overlay.addEventListener('click', function(e) {
      if (e.target === overlay) close();
    });

    document.body.appendChild(overlay);
  }

  function setButtonLoading(btnId, loading) {
    const btn = document.getElementById(btnId);
    if (!btn) return;
    // 先保存原始文字（仅第一次）
    if (!btn._originalText) btn._originalText = btn.textContent;
    if (loading) {
      btn.disabled = true;
      btn.innerHTML = '<span class="auth-loading"></span>' + _authT('msg_processing');
    } else {
      btn.disabled = false;
      btn.textContent = btn._originalText || '确定';
    }
  }

  // ========== API 调用 ==========

  const API_TIMEOUT_MS = 15000;  // API 请求超时 15 秒

  async function apiCall(path, body) {
    try {
      const headers = { 'Content-Type': 'application/json' };
      const token = getToken();
      if (token) headers['Authorization'] = 'Bearer ' + token;

      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT_MS);

      const res = await fetch(LOCAL_BACKEND + '/api/auth/proxy/' + path.slice(1), {
        method: 'POST',
        headers,
        body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      // 处理 401（token失效/未登录）
      if (res.status === 401) {
        console.error('[Auth] API 401 Unauthorized:', path);
        return { code: -401, detail: '登录已过期或未登录，请重新登录' };
      }

      let data;
      try {
        data = await res.json();
      } catch (jsonErr) {
        console.error('[Auth] API response not JSON:', path, res.status);
        return { code: -1, detail: '服务器响应异常（HTTP ' + res.status + '）' };
      }
      // 处理非自定义格式的响应（FastAPI 默认错误等）
      if (!res.ok && !data.code && data.detail) {
        let msg = '';
        if (typeof data.detail === 'string') {
          msg = data.detail;
        } else if (Array.isArray(data.detail)) {
          // Pydantic 验证错误：[{msg: "...", type: "...", loc: [...]}]
          // 显示具体缺失的字段名，而非笼统翻译
          const first = data.detail[0];
          if (first && first.loc && Array.isArray(first.loc)) {
            const fieldName = first.loc[first.loc.length - 1] || 'unknown';
            msg = (first.msg || '参数错误') + '（' + fieldName + '）';
          } else {
            msg = (first && first.msg) || JSON.stringify(data.detail);
          }
          console.error('[Auth] Pydantic validation error:', JSON.stringify(data.detail));
        } else if (typeof data.detail === 'object') {
          msg = data.detail.message || data.detail.msg || JSON.stringify(data.detail);
        } else {
          msg = String(data.detail);
        }
        // 翻译常见英文错误（仅对字符串消息，不覆盖已格式化的 422 详情）
        const translations = {
          'not found': '请求的接口不存在，请联系管理员检查服务器',
          'unauthorized': '未授权或激活码/密码错误',
          'forbidden': '没有权限',
          'method not allowed': '请求方式不正确',
          'internal server error': '服务器内部错误',
          'bad request': '请求参数有误',
          'value error': '输入值有误，请检查',
          'validation error': '数据格式有误',
        };
        const lower = msg.toLowerCase();
        for (const [key, val] of Object.entries(translations)) {
          if (lower.includes(key)) return { code: -1, detail: val };
        }
        return { code: -1, detail: msg };
      }
      return data;
    } catch (e) {
      if (e.name === 'AbortError') {
        console.error('[Auth] API call timeout:', path);
        return { code: -1, detail: '请求超时，请检查网络' };
      }
      console.error('[Auth] API call failed:', e);
      return { code: -1, detail: '无法连接到授权服务器' };
    }
  }

  async function apiGet(path) {
    try {
      const headers = { 'Content-Type': 'application/json' };
      const token = getToken();
      if (token) headers['Authorization'] = 'Bearer ' + token;

      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT_MS);

      const res = await fetch(LOCAL_BACKEND + '/api/auth/proxy/' + path.slice(1), { headers, signal: controller.signal });
      clearTimeout(timeoutId);

      // 处理 401（token失效/未登录）
      if (res.status === 401) {
        console.error('[Auth] API GET 401 Unauthorized:', path);
        return { code: -401, detail: '登录已过期或未登录，请重新登录' };
      }

      let data;
      try {
        data = await res.json();
      } catch (jsonErr) {
        console.error('[Auth] API GET response not JSON:', path, res.status);
        return { code: -1, detail: '服务器响应异常（HTTP ' + res.status + '）' };
      }
      return data;
    } catch (e) {
      if (e.name === 'AbortError') {
        console.error('[Auth] API GET timeout:', path);
        return { code: -1, detail: '请求超时，请检查网络' };
      }
      console.error('[Auth] API GET failed:', e);
      return { code: -1, detail: '无法连接到授权服务器' };
    }
  }

  // ========== 登录/注册 ==========

  let _agreementAccepted = false;

  window.__onAgreementChange = function(checked) {
    _agreementAccepted = checked;
    const btn = document.getElementById('auth-login-btn');
    if (btn) btn.style.opacity = checked ? '1' : '0.5';
    // 也控制一键登录按钮
    const quickBtn = document.getElementById('auth-quick-login-btn');
    if (quickBtn) quickBtn.style.opacity = checked ? '1' : '0.5';
  };

  window.__showAgreement = function() {
    var existing = document.getElementById('auth-agreement-dialog');
    if (existing) { existing.remove(); return; }

    var overlay = document.createElement('div');
    overlay.id = 'auth-agreement-dialog';
    // 关键修复：整个弹窗必须声明 no-drag，否则 Electron 会把点击当窗口拖拽
    overlay.style.cssText = 'position:fixed;inset:0;z-index:999999;background:rgba(0,0,0,0.7);display:flex;align-items:center;justify-content:center;padding:20px;-webkit-app-region:no-drag;';
    overlay.addEventListener('click', function(e) { if (e.target === overlay) overlay.remove(); });

    // 用 DOM API 构建内容（避免 onclick 被 CSP 拦截）
    var dialog = document.createElement('div');
    dialog.style.cssText = 'background:#111827;border-radius:16px;width:100%;max-width:520px;max-height:80vh;display:flex;flex-direction:column;border:1px solid rgba(255,255,255,0.08);';

    var header = document.createElement('div');
    header.style.cssText = 'display:flex;justify-content:space-between;align-items:center;padding:20px 24px 12px;flex-shrink:0;';
    var title = document.createElement('div');
    title.textContent = _authT('agreement_title');
    title.style.cssText = 'font-size:17px;font-weight:700;color:#e2e8f0;';
    var closeBtn = document.createElement('button');
    closeBtn.innerHTML = '&times;';
    closeBtn.style.cssText = 'width:auto;height:auto;border:none;background:none;color:rgba(255,255,255,0.35);font-size:22px;cursor:pointer;line-height:1;padding:4px 8px;transition:color .15s;flex-shrink:0;font-family:system-ui;';
    closeBtn.onmouseenter = function(){ closeBtn.style.color='rgba(239,68,68,0.85)'; };
    closeBtn.onmouseleave = function(){ closeBtn.style.color='rgba(255,255,255,0.35)'; };
    closeBtn.addEventListener('click', function() { overlay.remove(); });
    header.appendChild(title);
    header.appendChild(closeBtn);

    var body = document.createElement('div');
    body.className = 'auth-agreement-body';  // 加类名，方便定位
    body.style.cssText = 'padding:4px 24px 24px;overflow-y:auto;color:rgba(255,255,255,0.6);font-size:13px;line-height:1.85;text-align:justify;-webkit-overflow-scrolling:touch;overscroll-behavior:contain;cursor:grab;user-select:text;' +
      /* 显示窄滚动条 */ 'scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.2) transparent;scroll-behavior:smooth;';
    // 给协议内容区加鼠标拖拽滚动（触摸式）
    (function(el){
      var dragging = false, startY = 0, startTop = 0;
      el.addEventListener('mousedown', function(e){
        if(e.target.tagName === 'A' || e.button !== 0) return;
        dragging = true;
        startY = e.pageY;
        startTop = el.scrollTop;
        el.style.cursor = 'grabbing';
        el.style.userSelect = 'none';
        e.preventDefault();
      });
      document.addEventListener('mousemove', function(e){
        if(!dragging) return;
        var dy = e.pageY - startY;
        el.scrollTop = startTop - dy * 1.5;
      });
      document.addEventListener('mouseup', function(){
        if(!dragging) return;
        dragging = false;
        el.style.cursor = 'grab';
        el.style.userSelect = 'text';
      });
    })(body);
    body.innerHTML = '<style>#auth-agreement-dialog ::-webkit-scrollbar{width:6px;}#auth-agreement-dialog ::-webkit-scrollbar-thumb{background:rgba(255,255,255,.2);border-radius:100px;}#auth-agreement-dialog ::-webkit-scrollbar-track{background:transparent;}</style>' +

      '<p style="color:rgba(255,255,255,0.4);font-size:12px;margin-top:10px;">更新日期：2026年4月22日&#12288;生效日期：2026年4月23日</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">一、协议说明</p>' +
      '<p>欢迎使用 Lin渊Claw（以下简称&#x201C;本软件&#x201D;）。本协议是您（以下简称&#x201C;用户&#x201D;）与本软件开发者（以下简称&#x201C;开发者&#x201D;）之间关于使用本软件所订立的具有约束力的法律文件。</p>' +
      '<p>在使用本软件前，请您务必审慎阅读、充分理解本协议的全部内容，特别是以加粗标识的免责条款和第三方平台风险提示条款。如您不同意本协议的任何条款，请勿安装或使用本软件。</p>' +
      '<p>一旦您勾选&#x201C;我已阅读并同意&#x201D;并开始使用（包括但不限于注册激活码账号、登录软件、进入主界面等行为），即表示您已阅读、理解并同意受本协议的全部条款约束。</p>' +
      '<p>本软件是一款本地化运行的桌面自动化辅助工具：通过AI视觉识别技术读取用户指定的应用程序界面内容，利用大语言模型和多模态视觉模型进行理解与分析，再通过模拟人类键盘鼠标操作的方式协助用户完成消息处理。本软件不内置、不绑定、不默认、也不强制用户在任何特定的第三方社交或办公平台上使用，用户在何种应用程序上使用本软件，完全由用户个人独立决定。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">二、软件功能说明</p>' +
      '<p><strong>2.1 本软件的核心功能包括：</strong></p>' +
      '<p style="padding-left:12px;">&#183; 视觉识别：用户自行选择配置多模态视觉模型API，对用户指定的应用程序界面进行截图识别，读取其中可见的文字和界面信息；</p>' +
      '<p style="padding-left:12px;">&#183; 智能分析：用户自行选择配置大语言模型API，对识别到的内容进行分析理解，生成回复建议或执行决策；</p>' +
      '<p style="padding-left:12px;">&#183; 模拟操作：通过模拟人类键盘鼠标操作的方式，在用户指定的应用程序中执行打字、点击等动作。</p>' +
      '<p><strong>2.2</strong> 本软件的AI能力依赖于用户自行申请并配置的第三方大模型API。本软件本身不提供任何API密钥，也不代为中转、代理或存储用户的API调用。用户需自行前往以下国内大厂平台申请API密钥并承担相应费用：</p>' +
      '<p style="padding-left:12px;">&#183; 腾讯混元大模型（腾讯云计算（北京）有限责任公司）</p>' +
      '<p style="padding-left:12px;">&#183; 阿里通义千问（通义云启（杭州）信息技术有限公司）</p>' +
      '<p style="padding-left:12px;">&#183; 火山引擎豆包大模型（北京火山引擎科技有限公司）</p>' +
      '<p style="padding-left:12px;">&#183; 智谱GLM大模型（北京智谱华章科技股份有限公司）</p>' +
      '<p style="padding-left:12px;">&#183; 及其他用户自行选择的中国国内正规大模型服务商</p>' +
      '<p><strong>2.3</strong> 用户理解并确认：其通过上述第三方API上传数据的行为，受其与相应第三方服务商之间的协议约束。各国内大厂均已在各自的隐私政策中承诺&#x201C;不使用用户输入数据进行模型训练&#x201D;。用户应自行阅读并遵守其选用的第三方AI服务商的用户协议与隐私政策。</p>' +
      '<p><strong>2.4</strong> 本软件采用授权使用制。首次注册用户可享有3天免费试用期，试用到期后需购买激活码获得正式授权方可继续使用全部功能。授权到期后软件将自动停止提供服务。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">三、账号注册与授权管理</p>' +
      '<p><strong>3.1</strong> 用户通过激活码注册账号，激活码即为您的唯一登录凭证。用户应妥善保管激活码和密码，账号下的所有行为均视为用户本人所为。</p>' +
      '<p><strong>3.2</strong> 同一台设备默认最多可注册 3个 账号。未经开发者书面同意，用户不得将激活码、账号或本软件以任何形式转让、出售、出租或出借给第三方。</p>' +
      '<p><strong>3.3</strong> 用户不得利用技术手段规避本软件的授权验证机制、设备绑定机制或安全防护措施。</p>' +
      '<p><strong>3.4</strong> 本软件通过设备指纹（硬件信息经不可逆哈希处理后的字符串）进行设备唯一性校验，以保护您的账号不被他人盗用，并防止授权滥用。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">四、AI功能重要声明</p>' +
      '<p><strong>4.1</strong> 本软件集成的AI功能由用户自行选用的第三方大语言模型及多模态视觉模型提供服务。AI生成的内容仅供参考，不代表开发者的立场或观点。</p>' +
      '<p><strong>4.2</strong> 用户应对AI生成的所有内容进行独立判断和审慎审核。AI输出可能存在不准确、不完整或有偏差的情况，用户不得直接将未经核实的内容用于涉及重大利益的决策或对外发布。</p>' +
      '<p><strong>4.3</strong> 因用户不当使用AI功能而产生的任何后果（包括但不限于经济损失、法律纠纷、名誉损失等），由用户自行承担。</p>' +
      '<p><strong>4.4</strong> 用户承诺不会利用本软件的AI功能生成违法违规、侵犯他人权益或违背公序良俗的内容。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">五、用户行为规范</p>' +
      '<p><strong>5.1</strong> 用户不得利用本软件从事任何违反中华人民共和国法律法规的活动，包括但不限于：</p>' +
      '<p style="padding-left:12px;">&#183; 制作、复制、发布、传播涉黄、涉暴、涉恐、反动、虚假信息等违法内容；</p>' +
      '<p style="padding-left:12px;">&#183; 侵犯他人知识产权、隐私权、名誉权或其他合法权益；</p>' +
      '<p style="padding-left:12px;">&#183; 实施任何可能损害第三方利益或社会公共利益的活动。</p>' +
      '<p><strong>5.2</strong> 用户不得利用本软件发送垃圾信息、诈骗信息、骚扰信息或其他违法及违规内容。</p>' +
      '<p><strong>5.3</strong> 用户不得对本软件进行反向工程、反汇编、反编译或以其他方式尝试获取源代码。</p>' +
      '<p><strong>5.4</strong> 用户不得对本软件进行复制、分发、传播或用于商业转售。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">六、付费与退款</p>' +
      '<p><strong>6.1</strong> 授权使用期限自激活之日起计算。充值成功后，使用期限在原有到期时间基础上叠加；若已过期，则从充值之日起重新计算。</p>' +
      '<p><strong>6.2</strong> 鉴于本软件提供3天免费试用期，用户在购买正式授权前已有充分机会体验和评估软件功能，且激活码一经使用即产生授权服务价值。因此：</p>' +
      '<p style="padding-left:12px;">&#183; 正式授权购买完成后原则上不支持退款（用户未激活使用的激活码除外，可联系开发者协商处理）；</p>' +
      '<p style="padding-left:12px;">&#183; 如因本软件自身功能存在重大缺陷导致无法正常使用，且开发者在收到用户书面通知后30日内未能修复的，用户可联系开发者协商退款事宜。</p>' +
      '<p><strong>6.3</strong> 如因用户自行选用的应用程序的平台规则变更，导致本软件在特定应用程序上的功能受限或无法使用，此种情形属于第三方平台政策导致，不属于本软件自身质量问题，用户不得以此为由要求退款。开发者在停止相应功能前将通过公告提前通知用户。</p>' +
      '<p><strong>6.4</strong> 开发者有权根据市场情况调整价格方案，调整后的价格对新充值订单生效。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">七、免责声明</p>' +
      '<p style="color:rgba(239,68,68,0.8);font-weight:600;">&#9888;&#65039; 重要提示&#8212;&#8212;请仔细阅读以下免责条款：</p>' +
      '<p><strong>7.1 服务可用性：</strong>本软件按&#x201C;现状&#x201D;提供，开发者不保证服务不中断、无错误或不出现延迟。因系统维护、升级、不可抗力（包括但不限于自然灾害、战争、政策变化、网络攻击等）原因导致的服务中断，开发者不承担赔偿责任。</p>' +
      '<p><strong>7.2 结果准确性：</strong>AI生成的内容及软件功能输出结果仅供用户参考，不构成任何专业建议。用户应根据自身情况独立判断，开发者不对结果的准确性、完整性、适用性作任何明示或暗示保证。</p>' +
      '<p><strong>7.3 间接损失：</strong>对于因使用或无法使用本软件而导致的任何间接损失、附带损失或惩罚性赔偿（包括但不限于利润损失、数据丢失、业务中断、商誉损害等），除非法律强制规定，否则开发者不予承担。</p>' +
      '<p><strong>7.4 第三方服务依赖：</strong>本软件依赖用户自行选用的第三方AI模型接口及云服务。因第三方服务商的故障、服务变更、服务终止或数据泄露而导致的问题，开发者将在合理范围内协助解决，但不承担第三方服务商的任何责任。</p>' +
      '<p><strong>7.5 用户违规行为：</strong>如用户违反本协议或法律法规，由此产生的一切法律责任和经济损失由用户自行承担。因此给开发者造成损失的，用户应当予以赔偿。</p>' +
      '<p style="color:rgba(239,68,68,0.7);font-weight:600;margin-top:14px;">&#9888;&#65039; <strong>7.6 第三方平台规则风险&#8212;&#8212;用户完全自甘风险（核心条款）</strong></p>' +
      '<p>您在使用本软件前，应当已经充分知悉并理解以下事实：目前市面上的主流社交平台及即时通讯软件，在其各自的服务协议中，均明确禁止任何形式的非官方自动化操作、脚本运行或外挂行为。使用本软件进行辅助操作，存在被相关平台判定为违规行为的可能性，从而导致您的账号面临处置风险。</p>' +
      '<p>您在自行选定的社交或办公平台（以下统称&#x201C;目标平台&#x201D;）上启用本软件进行辅助操作，可能触发目标平台的风控系统，从而导致：</p>' +
      '<p style="padding-left:12px;">&#183; <strong>账号受限风险：</strong>您的目标平台账号可能被警告、限制部分功能、临时冻结，乃至永久封禁并清空所有数据；</p>' +
      '<p style="padding-left:12px;">&#183; <strong>数据与服务不可恢复风险：</strong>如因账号被封禁导致聊天记录、联系人、支付功能等数据或服务无法恢复，相应后果由您自行承担；</p>' +
      '<p style="padding-left:12px;">&#183; <strong>政策变更风险：</strong>目标平台的运营规则可能随时更新，开发者无法保证本软件始终符合所有目标平台的最新政策要求；</p>' +
      '<p style="padding-left:12px;">&#183; <strong>完全自甘风险：</strong>您是否使用本软件、在哪个目标平台上使用、以何种方式使用，均为您个人的独立决定。因使用本软件导致目标平台账号异常或被封禁而产生的一切后果（包括但不限于经济损失、客户流失、商业机会丧失等），<strong>全部由用户自行承担</strong>，开发者不对此承担任何形式的责任。</p>' +
      '<p style="color:rgba(239,68,68,0.6);font-size:12px;margin-top:6px;">&#10022; 您勾选同意本协议即表示：您已年满18周岁，已充分理解上述风险，并确认您是在完全知情且自愿的前提下，使用本软件在您自行选定的目标平台上进行辅助操作。您确认自甘包括账号被封禁在内的一切风险，并放弃就此类第三方平台处罚措施向开发者提出任何索赔或退款要求。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">八、知识产权</p>' +
      '<p><strong>8.1</strong> 本软件的全部代码、设计、图标、界面及其他元素均归开发者所有，受《中华人民共和国著作权法》等相关法律保护。</p>' +
      '<p><strong>8.2</strong> 用户通过本软件AI功能生成的内容，其知识产权归属遵循用户选用的AI服务商的授权条款及相关法律法规规定。</p>' +
      '<p><strong>8.3</strong> 未经开发者书面许可，任何人不得对本软件进行反向工程、反汇编、反编译或以其他方式尝试获取源代码。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">九、隐私保护</p>' +
      '<p><strong>9.1 信息收集原则</strong></p>' +
      '<p>本软件遵循最小必要原则，仅收集为实现激活码授权验证、设备绑定与安全防护所必需的最低限度信息。</p>' +
      '<p><strong>9.2 信息收集范围</strong></p>' +
      '<p>信息类型：激活码 &#8212; 具体内容：用户注册时使用的激活码字符串 &#8212; 收集目的：账号识别与授权验证</p>' +
      '<p>信息类型：设备指纹 &#8212; 具体内容：硬件信息（如主板序列号等）经不可逆哈希处理后的字符串 &#8212; 收集目的：设备唯一性校验，防止账号共享与授权滥用</p>' +
      '<p><strong>9.3 本软件绝不收集的信息</strong></p>' +
      '<p>本软件的本地客户端代码及服务器端架构均不包含以下信息的采集、存储或传输功能：</p>' +
      '<p style="padding-left:12px;">&#183; 不收集用户的姓名、手机号码、身份证号等个人身份信息；</p>' +
      '<p style="padding-left:12px;">&#183; 不收集用户的登录IP地址；</p>' +
      '<p style="padding-left:12px;">&#183; 不收集用户的GPS地理位置信息；</p>' +
      '<p style="padding-left:12px;">&#183; 不收集用户在任何第三方平台上的账号名称、密码、头像；</p>' +
      '<p style="padding-left:12px;">&#183; 不收集用户的联系人列表、好友信息、群组信息。</p>' +
      '<p><strong>9.4 用户操作数据的处理</strong></p>' +
      '<p><strong>9.4.1</strong> 用户在本软件中的聊天上下文记录、联系人身份信息、配置文件等全部数据均存储在用户本地设备，开发者没有任何技术手段可以远程访问、查看或获取这些数据。</p>' +
      '<p><strong>9.4.2</strong> 本软件通过本地OCR视觉识别技术读取目标平台窗口内容。为生成回复建议，识别的文字和图像内容会通过加密传输发送至用户自行选用的中国国内大语言模型及多模态视觉模型API服务商进行处理。API服务商需由用户自行开通并签署其服务协议，传输过程的加密与数据保护由API服务商提供。由于用户限定的API服务商均为中国国内大厂，其服务器均部署在中国境内，用户数据不会传输至境外。</p>' +
      '<p><strong>9.4.3</strong> 开发者不会在服务器端存储用户的任何聊天内容或操作数据。开发者不对用户的任何聊天记录、联系人数据、朋友圈数据进行远程监控、查看或获取。</p>' +
      '<p><strong>9.4.4</strong> 用户理解并同意：用户在目标平台上发送的消息内容，其法律责任由用户自行承担。开发者对用户通过本软件发送的任何消息内容不承担审核或监督义务。</p>' +
      '<p><strong>9.5 信息使用与保护</strong></p>' +
      '<p><strong>9.5.1</strong> 上述信息仅用于：激活码绑定与授权管理、设备唯一性校验与安全防护、软件正常功能运行保障。</p>' +
      '<p><strong>9.5.2</strong> 除法律法规另有强制性规定外，开发者不会向任何第三方提供用户的个人信息。</p>' +
      '<p><strong>9.5.3</strong> 开发者采取合理的技术措施（包括但不限于：对存储的密码进行哈希处理、对通信数据进行加密传输、实施访问控制与调用频率限制等）保护用户信息安全，防止数据被未经授权访问、使用或泄露。</p>' +
      '<p><strong>9.6 用户权利</strong></p>' +
      '<p>依据《中华人民共和国个人信息保护法》，用户对其个人信息享有查询、更正、删除的权利。如需行使上述权利，请联系开发者。开发者将在15个工作日内予以处理并反馈结果。</p>' +
      '<p><strong>9.7 数据保留</strong></p>' +
      '<p>与用户相关的授权数据仅在其授权有效期内保留。授权到期后，相关数据保留不超过180天，逾期将自动清理或匿名化处理（法律法规另有明确要求的除外）。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">十、安全与违规处理</p>' +
      '<p><strong>10.1</strong> 为保障服务安全与公平性，开发者会监控激活码的使用情况和设备绑定情况，检测异常使用模式（如同一激活码在多台设备上频繁切换等）。一经发现异常，开发者将根据核实情况采取限制使用权限等措施。</p>' +
      '<p><strong>10.2</strong> 任何用户权限的冻结或终止均由开发者基于违规行为的性质、严重程度及事实核查结果进行人工判定并执行，不采用全自动封禁机制。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">十一、协议变更与终止</p>' +
      '<p><strong>11.1</strong> 开发者在需要对协议内容进行变更时，将提前7日通过本软件登录界面弹窗或公告方式向用户发出通知，明确告知协议变更的内容和生效时间。您在此期间内未明确提出异议且继续使用本软件的，视为已接受变更后的协议内容。</p>' +
      '<p><strong>11.2</strong> 如用户不同意变更后的协议，可在协议生效前停止使用本软件，并就未到期的授权期限与开发者协商处理。</p>' +
      '<p><strong>11.3</strong> 如用户违反本协议（特别是第四、五条），开发者有权终止其使用权限。因违反国家法律法规或本协议而被终止使用权限的，开发者无需退还已支付的费用。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">十二、其他</p>' +
      '<p><strong>12.1</strong> 本协议的订立、效力、解释及争议解决均适用中华人民共和国法律（不包含冲突法规则）。</p>' +
      '<p><strong>12.2</strong> 因本协议引起的或与本协议有关的任何争议，双方应首先友好协商解决；协商不成的，任何一方均有权向开发者所在地有管辖权的人民法院提起诉讼。</p>' +
      '<p><strong>12.3</strong> 本协议各条款的标题仅为阅读方便而设，不影响条款的含义与解释。</p>' +
      '<p><strong>12.4</strong> 本协议中如部分条款被认定为无效或不可执行，不影响其他条款的效力。</p>' +
      '<p><strong>12.5</strong> 本协议是开发者与用户之间关于本软件使用的完整协议，取代此前双方就本软件使用事宜进行的任何口头或书面沟通。</p>' +

      '<p style="color:#a5b4fc;font-weight:600;margin-top:18px;font-size:14px;">十三、联系方式</p>' +
      '<p>如您对本协议或隐私保护有任何疑问、意见或权利请求，请联系开发者：</p>' +
      '<p style="margin-top:4px;">联系方式：请通过项目仓库的 Issue 区反馈</p>';

    dialog.appendChild(header);
    dialog.appendChild(body);
    overlay.appendChild(dialog);
    document.body.appendChild(overlay);
  };

  window.__showLogin = function() {
    document.getElementById('auth-login-form').style.display = 'flex';
    document.getElementById('auth-register-form').style.display = 'none';
    document.getElementById('auth-forgot-form').style.display = 'none';
    document.getElementById('auth-reset-form').style.display = 'none';
    document.getElementById('auth-error').style.display = 'none';
    document.getElementById('auth-success').style.display = 'none';
  };

  /** 显示注册表单（自动生成激活码） */
  window.__showRegister = function() {
    document.getElementById('auth-login-form').style.display = 'none';
    document.getElementById('auth-register-form').style.display = 'flex';
    document.getElementById('auth-forgot-form').style.display = 'none';
    document.getElementById('auth-reset-form').style.display = 'none';
    document.getElementById('auth-error').style.display = 'none';
    document.getElementById('auth-success').style.display = 'none';
    // 自动生成激活码
    _autoGenerateCode();
  };

  /** 显示忘记密码表单 */
  window.__showForgotPassword = function() {
    document.getElementById('auth-login-form').style.display = 'none';
    document.getElementById('auth-register-form').style.display = 'none';
    document.getElementById('auth-forgot-form').style.display = 'flex';
    document.getElementById('auth-reset-form').style.display = 'none';
    document.getElementById('auth-error').style.display = 'none';
    document.getElementById('auth-success').style.display = 'none';
    document.getElementById('auth-forgot-status').style.display = 'none';
  };

  /** 显示重置密码表单（管理员审批通过后） */
  window.__showResetPassword = function() {
    document.getElementById('auth-login-form').style.display = 'none';
    document.getElementById('auth-register-form').style.display = 'none';
    document.getElementById('auth-forgot-form').style.display = 'none';
    document.getElementById('auth-reset-form').style.display = 'flex';
    document.getElementById('auth-error').style.display = 'none';
    document.getElementById('auth-success').style.display = 'none';
  };

  /** 一键登录：激活码已保存，直接登录 */
  window.__quickLogin = async function() {
    const lastCode = getLastPhone();
    if (!lastCode) {
      window.__showLogin();
      return;
    }

    // 隐藏一键登录卡片和登录表单，显示密码输入
    const quickArea = document.getElementById('auth-quick-login-area');
    if (quickArea) quickArea.style.display = 'none';
    document.getElementById('auth-login-form').style.display = 'none';

    // 创建简洁的密码输入卡片
    const pwdCard = document.createElement('div');
    pwdCard.id = 'auth-quick-pwd-card';
    pwdCard.style.cssText = 'width:100%;height:100%;display:flex;flex-direction:column;justify-content:space-evenly;';
    pwdCard.innerHTML = `
      <div style="color:rgba(255,255,255,0.6);font-size:14px;">
        ${_authT('logging_in_as')} <span style="color:#fff;font-weight:600;font-family:monospace;">${_escHtml(lastCode)}</span>
      </div>
      <div class="auth-field">
        <input type="password" id="auth-quick-password" placeholder="${_authT('quick_pwd_placeholder')}" autocomplete="current-password">
      </div>
      <div style="display:flex;align-items:center;justify-content:center;gap:6px;padding:0 4px;text-align:center;margin:8px 0;">
        <input type="checkbox" id="auth-quick-agree-check" style="margin:0;width:14px;height:14px;accent-color:#6366f1;cursor:pointer;" onchange="window.__onAgreementChange(this.checked)">
        <label for="auth-quick-agree-check" style="font-size:12px;color:rgba(255,255,255,0.45);line-height:1.5;cursor:pointer;">
          ${_authT('agree_prefix')}<span onclick="event.stopPropagation();window.__showAgreement()" style="color:#818cf8;text-decoration:underline;cursor:pointer;">${_authT('agreement_link')}</span>
        </label>
      </div>
      <button class="auth-btn auth-btn-primary" id="auth-quick-login-btn" onclick="window.__doQuickLogin()">${_authT('quick_login_btn')}</button>
      <p class="auth-switch" onclick="window.__cancelQuickLogin()">${_authT('use_other_code')}</p>
    `;
    document.getElementById('auth-form-area').insertBefore(pwdCard, document.getElementById('auth-form-area').firstChild);

    // 自动聚焦密码框 + 回车登录
    requestAnimationFrame(() => {
      const pwdInput = document.getElementById('auth-quick-password');
      if (pwdInput) {
        pwdInput.focus();
        pwdInput.addEventListener('keydown', function(e) { if (e.key === 'Enter') window.__doQuickLogin(); });
      }
    });
  };

  window.__doQuickLogin = async function() {
    const password = document.getElementById('auth-quick-password').value;
    if (!password) { showAuthError(_authT('err_input_pwd')); return; }
    if (!_agreementAccepted) { showAuthError(_authT('err_agree_terms')); return; }

    const btn = document.getElementById('auth-quick-login-btn');
    if (btn) btn.disabled = true;

    const lastCode = getLastPhone();
    const machineId = await getMachineIdAsync();
    const res = await apiCall('/api/login', { activation_code: lastCode, password, machine_id: machineId });

    if (btn) btn.disabled = false;

    if (res.code === 0) {
      // 一键登录响应包含 server_time，立即同步时间校准
      if (res.data.server_time) {
        _syncServerTime(res.data.server_time);
      }
      saveToken(res.data.token, res.data.user);
      markManualLogin();
      console.log('[Auth] Quick login success:', res.data.user.activation_code || res.data.user.phone);
      await deviceLogin();
    } else {
      showAuthError(res.detail || _authT('err_login_failed'));
    }
  };

  window.__cancelQuickLogin = function() {
    const pwdCard = document.getElementById('auth-quick-pwd-card');
    if (pwdCard) pwdCard.remove();
    const quickArea = document.getElementById('auth-quick-login-area');
    if (quickArea) quickArea.style.display = '';
    document.getElementById('auth-login-form').style.display = 'flex';
  };

  /** 登录（v3：激活码 + 密码） */
  window.__authLogin = async function() {
    const code = document.getElementById('auth-phone').value.trim();
    const password = document.getElementById('auth-password').value;
    if (!code) { showAuthError(_authT('err_input_code')); return; }
    if (!password) { showAuthError(_authT('err_input_pwd')); return; }
    if (!_agreementAccepted) { showAuthError(_authT('err_agree_terms')); return; }

    setButtonLoading('auth-login-btn', true);
    const machineId = await getMachineIdAsync();
    const res = await apiCall('/api/login', { activation_code: code.toUpperCase(), password, machine_id: machineId });
    setButtonLoading('auth-login-btn', false);

    if (res.code === 0) {
      if (res.data.server_time) {
        _syncServerTime(res.data.server_time);
      }
      saveToken(res.data.token, res.data.user);
      markManualLogin();
      console.log('[Auth] Login success:', res.data.user.activation_code);
      await deviceLogin();
    } else {
      showAuthError(res.detail || _authT('err_login_failed2'));
    }
  };

  window.__authRegister = async function() {
    const code = document.getElementById('auth-reg-code').value.trim();
    const password = document.getElementById('auth-reg-password').value;
    const confirm = document.getElementById('auth-reg-confirm').value;

    if (!code) { showAuthError(_authT('err_code_not_ready')); return; }
    if (password !== confirm) { showAuthError(_authT('err_pwd_mismatch')); return; }
    if (password.length < 6) { showAuthError(_authT('err_pwd_too_short')); return; }
    if (!/[a-z]/.test(password) || !/[A-Z]/.test(password)) { showAuthError(_authT('err_pwd_case')); return; }

    setButtonLoading('auth-register-btn', true);
    const machineId = await getMachineIdAsync();
    const res = await apiCall('/api/register', {
      activation_code: code.toUpperCase(),
      password,
      machine_id: machineId,
    });
    setButtonLoading('auth-register-btn', false);

    if (res.code === 0) {
      if (res.data.server_time) {
        _syncServerTime(res.data.server_time);
      }
      _showRegSuccessDialog(code, password, res.data.token, res.data.user);
    } else {
      showAuthError(res.detail || _authT('err_register_failed'));
    }
  };

  /** 从服务器自动生成激活码并填入注册表单 */
  async function _autoGenerateCode() {
    const loadingEl = document.getElementById('auth-reg-code-loading');
    const readyEl = document.getElementById('auth-reg-code-ready');
    const codeInput = document.getElementById('auth-reg-code');

    // 重置状态
    if (loadingEl) loadingEl.style.display = 'block';
    if (readyEl) readyEl.style.display = 'none';
    if (codeInput) codeInput.value = '';

    try {
      // 先获取设备指纹，再请求自动生成激活码
      const machineId = await getMachineIdAsync();
      const res = await apiCall('/api/auto_generate_code', { machine_id: machineId });
      if (res.code === 0 && res.data && res.data.activation_code) {
        if (codeInput) codeInput.value = res.data.activation_code;
        if (loadingEl) loadingEl.style.display = 'none';
        if (readyEl) readyEl.style.display = 'block';
      } else {
        // 对用户隐藏技术细节（如"设备指纹"等敏感词），统一显示友好提示
        const detail = res.detail || '生成失败';
        const friendlyMsg = detail.includes('指纹') || detail.includes('设备')
          ? _authT('err_env_init')
          : detail;
        if (loadingEl) loadingEl.innerHTML = '<span style="color:rgba(255,255,255,0.4);font-size:12px;">' +
          _escHtml(friendlyMsg) + '</span>';
      }
    } catch (e) {
      if (loadingEl) loadingEl.innerHTML = '<span style="color:rgba(255,255,255,0.4);font-size:12px;">网络错误，请重试</span>';
    }
  }

  /** 复制激活码到剪贴板 */
  window.__copyRegCode = function() {
    const code = (document.getElementById('auth-reg-code') || {}).value;
    if (!code) return;
    navigator.clipboard.writeText(code).then(() => {
      const btn = document.getElementById('auth-reg-copy-btn');
      if (btn) {
        btn.textContent = _authT('copied_btn');
        btn.style.background = 'rgba(74,222,128,0.2)';
        btn.style.borderColor = 'rgba(74,222,128,0.4)';
        btn.style.color = '#4ade80';
        setTimeout(() => {
          btn.textContent = _authT('copy_btn');
          btn.style.background = 'rgba(99,102,241,0.1)';
          btn.style.borderColor = 'rgba(99,102,241,0.3)';
          btn.style.color = '#a5b4fc';
        }, 1500);
      }
    }).catch(() => {
      const ta = document.createElement('textarea');
      ta.value = code;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      const btn = document.getElementById('auth-reg-copy-btn');
      if (btn) { btn.textContent = _authT('copied_btn'); setTimeout(() => { btn.textContent = _authT('copy_btn'); }, 1500); }
    });
  };

  /** 提交忘记密码申请 */
  window.__requestPasswordReset = async function() {
    const codeInput = document.getElementById('auth-forgot-code');
    if (!codeInput || !codeInput.value.trim()) { showAuthError(_authT('err_input_code')); return; }

    const code = codeInput.value.trim().toUpperCase();
    const statusEl = document.getElementById('auth-forgot-status');

    setButtonLoading('auth-forgot-btn', true);
    try {
      const res = await apiCall('/api/request_password_reset', { activation_code: code });
      if (res.code === 0) {
        if (statusEl) {
          statusEl.style.display = 'block';
          statusEl.innerHTML = _authT('msg_apply_submitted') + '<br><span style="color:rgba(255,255,255,0.35);">' + _authT('msg_apply_submitted2') + '</span>';
        }
        // 开始轮询审批状态
        _pollResetApproved(code);
      } else {
        showAuthError(res.detail || _authT('err_submit_failed'));
      }
    } catch (e) {
      showAuthError(_authT('err_network'));
    }
    setButtonLoading('auth-forgot-btn', false);
  };

  /** 轮询检查管理员是否已审批密码重置 */
  function _pollResetApproved(code) {
    const pollInterval = setInterval(async () => {
      try {
        const res = await apiCall('/api/check_reset_approved', { activation_code: code });
        if (res.code === 0 && res.data && res.data.approved) {
          clearInterval(pollInterval);
          showAuthSuccess(_authT('msg_admin_approved'));
          // 切换到重置密码表单
          setTimeout(() => window.__showResetPassword(), 1000);
        }
      } catch (e) {
        // 轮询失败不提示，继续等
      }
    }, 5000); // 每5秒检查一次
    // 最多轮询10分钟
    setTimeout(() => { clearInterval(pollInterval); }, 600000);
    // 保存轮询ID以便切换页面时清除
    window.__resetPollInterval = pollInterval;
  }

  /** 执行密码重置 */
  window.__doResetPassword = async function() {
    const forgotCode = (document.getElementById('auth-forgot-code') || {}).value || '';
    const code = forgotCode.trim().toUpperCase();
    const newPwd = (document.getElementById('auth-reset-new-password') || {}).value || '';
    const confirmPwd = (document.getElementById('auth-reset-confirm-password') || {}).value || '';

    if (!code) { showAuthError(_authT('err_code_lost')); return; }
    if (!newPwd || newPwd.length < 6) { showAuthError(_authT('err_pwd_too_short')); return; }
    if (!/[a-z]/.test(newPwd) || !/[A-Z]/.test(newPwd)) { showAuthError(_authT('err_pwd_case')); return; }
    if (newPwd !== confirmPwd) { showAuthError(_authT('err_pwd_mismatch')); return; }

    setButtonLoading('auth-reset-btn', true);
    try {
      const machineId = await getMachineIdAsync();
      const res = await apiCall('/api/user/reset_password', {
        activation_code: code,
        new_password: newPwd,
        hardware_id: machineId,
      });
      if (res.code === 0) {
        showAuthSuccess(_authT('msg_pwd_reset_ok'));
        if (window.__resetPollInterval) { clearInterval(window.__resetPollInterval); }
        setTimeout(() => window.__showLogin(), 1500);
      } else {
        showAuthError(res.detail || _authT('err_reset_failed'));
      }
    } catch (e) {
      showAuthError(_authT('err_network'));
    }
    setButtonLoading('auth-reset-btn', false);
  };

  /** 注册成功弹窗：提醒用户保存激活码和密码，然后进入主界面 */
  function _showRegSuccessDialog(activationCode, password, token, user) {
    const existing = document.getElementById('auth-reg-success-dialog');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'auth-reg-success-dialog';
    overlay.style.cssText = `
      position: fixed; inset: 0; z-index: 999991;
      background: rgba(0,0,0,0.6); backdrop-filter: blur(6px);
      display: flex; align-items: center; justify-content: center;
      animation: auth-fadeIn 0.3s ease;
      -webkit-app-region: no-drag;
    `;
    overlay.innerHTML = `
      <div style="
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        border: 1px solid rgba(255,255,255,0.1); border-radius: 20px;
        padding: 32px 28px 24px 28px; color: #fff; max-width: 400px; width: 90%;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
        text-align: center;
      ">
        <div style="font-size:48px;margin-bottom:12px;">🎉</div>
        <div style="font-size:20px;font-weight:700;margin-bottom:6px;">${_authT('reg_success_title')}</div>
        <div style="font-size:13px;color:rgba(255,255,255,0.4);margin-bottom:24px;">${_authT('reg_success_hint')}</div>

        <div style="background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);
                    border-radius:14px;padding:16px;margin-bottom:12px;text-align:left;">
          <div style="font-size:11px;color:rgba(255,255,255,0.35);margin-bottom:6px;letter-spacing:1px;">${_authT('code_label')}</div>
          <div style="display:flex;align-items:center;gap:8px;">
            <div id="auth-reg-success-code" style="flex:1;font-family:monospace;font-size:14px;font-weight:600;
                 color:#a5b4fc;word-break:break-all;letter-spacing:0.5px;line-height:1.5;">${_escHtml(activationCode)}</div>
            <button id="auth-reg-success-copy-code" onclick="window.__copyRegSuccessCode()" style="
              flex-shrink:0;padding:6px 12px;border:1px solid rgba(99,102,241,0.3);border-radius:8px;
              background:rgba(99,102,241,0.1);color:#a5b4fc;font-size:12px;cursor:pointer;
              transition:all .2s;">${_authT('copy_btn')}</button>
          </div>
        </div>

        <div style="background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);
                    border-radius:14px;padding:16px;margin-bottom:20px;text-align:left;">
          <div style="font-size:11px;color:rgba(255,255,255,0.35);margin-bottom:6px;letter-spacing:1px;">${_authT('pwd_label')}</div>
          <div style="display:flex;align-items:center;gap:8px;">
            <div id="auth-reg-success-pwd" style="flex:1;font-family:monospace;font-size:14px;font-weight:600;
                 color:#fbbf24;word-break:break-all;">••••••</div>
            <button id="auth-reg-success-toggle-pwd" onclick="window.__toggleRegPwd()" style="
              flex-shrink:0;padding:6px 12px;border:1px solid rgba(251,191,36,0.3);border-radius:8px;
              background:rgba(251,191,36,0.1);color:#fbbf24;font-size:12px;cursor:pointer;
              transition:all .2s;">${_authT('show_btn')}</button>
            <button id="auth-reg-success-copy-pwd" onclick="window.__copyRegPwd()" style="
              flex-shrink:0;padding:6px 12px;border:1px solid rgba(251,191,36,0.3);border-radius:8px;
              background:rgba(251,191,36,0.1);color:#fbbf24;font-size:12px;cursor:pointer;
              transition:all .2s;">${_authT('copy_btn')}</button>
          </div>
        </div>

        <div style="font-size:11px;color:rgba(239,68,68,0.6);margin-bottom:20px;line-height:1.6;">
          ${_authT('reg_warning')}
        </div>

        <button id="auth-reg-success-enter-btn" style="
          width:100%;padding:14px;border:none;border-radius:14px;
          background:linear-gradient(135deg,#667eea,#764ba2);
          color:#fff;font-size:15px;font-weight:600;cursor:pointer;
          transition:all .2s;
        ">${_authT('saved_enter_btn')}</button>
      </div>
    `;

    // 保存密码到闭包中（注册成功后只显示这一次）
    let _savedPassword = password;
    let _savedCode = activationCode;

    // 密码显示/隐藏
    window.__toggleRegPwd = function() {
      const pwdEl = document.getElementById('auth-reg-success-pwd');
      const toggleBtn = document.getElementById('auth-reg-success-toggle-pwd');
      if (pwdEl.textContent === '••••••') {
        pwdEl.textContent = _savedPassword;
        toggleBtn.textContent = _authT('hide_btn');
      } else {
        pwdEl.textContent = '••••••';
        toggleBtn.textContent = _authT('show_btn');
      }
    };

    // 复制激活码
    window.__copyRegSuccessCode = function() {
      navigator.clipboard.writeText(_savedCode).then(() => {
        const btn = document.getElementById('auth-reg-success-copy-code');
        btn.textContent = _authT('copied_btn');
        setTimeout(() => { btn.textContent = _authT('copy_btn'); }, 1500);
      }).catch(() => {
        const ta = document.createElement('textarea');
        ta.value = _savedCode; document.body.appendChild(ta);
        ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
        const btn = document.getElementById('auth-reg-success-copy-code');
        btn.textContent = _authT('copied_btn');
        setTimeout(() => { btn.textContent = _authT('copy_btn'); }, 1500);
      });
    };

    // 复制密码
    window.__copyRegPwd = function() {
      navigator.clipboard.writeText(_savedPassword).then(() => {
        const btn = document.getElementById('auth-reg-success-copy-pwd');
        btn.textContent = _authT('copied_btn');
        setTimeout(() => { btn.textContent = _authT('copy_btn'); }, 1500);
      }).catch(() => {
        const ta = document.createElement('textarea');
        ta.value = _savedPassword; document.body.appendChild(ta);
        ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
        const btn = document.getElementById('auth-reg-success-copy-pwd');
        btn.textContent = _authT('copied_btn');
        setTimeout(() => { btn.textContent = _authT('copy_btn'); }, 1500);
      });
    };

    // 点击"我已保存" → 关闭弹窗，执行登录流程
    overlay.querySelector('#auth-reg-success-enter-btn').onclick = function() {
      overlay.style.opacity = '0';
      overlay.style.transition = 'opacity 0.3s';
      setTimeout(() => {
        overlay.remove();
        // 清理闭包引用的密码
        _savedPassword = '';
        _savedCode = '';
      }, 300);

      // 继续正常的登录后流程（使用传入的 token 和 user，不依赖外部 res 变量）
      saveToken(token, user);
      markManualLogin();
      deviceLogin();
    };

    // 淡入动画
    const styleTag = document.createElement('style');
    styleTag.textContent = '@keyframes auth-fadeIn { from { opacity: 0; } to { opacity: 1; } }';
    overlay.prepend(styleTag);

    // 点击遮罩不关闭（防止误操作丢失信息）
    // overlay.addEventListener('click', function(e) { if (e.target === overlay) close(); });

    // 先挂载 DOM（确保 offsetWidth/offsetHeight 可用）
    document.body.appendChild(overlay);
  }

  // ========== 删除旧的短信发送函数（已废弃）==========

  // 发送短信（已废弃，保留空函数防报错）

window.__sendSms = async function() {
    showAuthError(_authT('err_sms_not_supported'));
  };

  // ========== 激活码续期 ==========

  /** 显示登录页内嵌的激活码续期表单（过期场景调用） */
  window.__showActivate = function() {
    const section = document.getElementById('auth-activate-section');
    if (section) section.style.display = 'block';
    // 自动聚焦激活码输入框
    requestAnimationFrame(() => {
      const input = document.getElementById('auth-activate-code');
      if (input) input.focus();
    });
  };

  window.__doActivate = async function() {
    const code = document.getElementById('auth-activate-code').value.trim();
    if (!code) { showAuthError(_authT('err_input_code')); return; }

    setButtonLoading('auth-activate-btn', true);
    const res = await apiCall('/api/activate', { code: code.toUpperCase() });
    setButtonLoading('auth-activate-btn', false);

    if (!res || res.code === -1) {
      // 区分具体错误类型
      const detail = (res && res.detail) || '';
      if (detail.includes('登录已过期') || detail.includes('未登录')) {
        showAuthError(_authT('err_expired_renew2'));
      } else {
        showAuthError(detail || '激活请求失败');
      }
      return;
    }

    if (res.code === 0) {
      showAuthSuccess(`激活成功！已增加 ${res.data.days_added} 天，到期时间: ${res.data.new_expire_at}`);
      document.getElementById('auth-activate-code').value = '';
      // 激活成功后重新校验
      setTimeout(async () => {
        const valid = await checkLicense();
        if (valid) {
          console.log('[Auth] License renewed, starting app...');
          addLogoutButton();
          _notifyBackendUserSwitch();  // 通知后端切换用户配置
          startHeartbeat();
          startForceSyncPolling();
        }
      }, 1500);
    } else {
      showAuthError(res.detail || '激活失败');
    }
  };

  // ========== 设备登录（一号一登） ==========

  async function deviceLogin() {
    const machineId = await getMachineIdAsync();
    const res = await apiCall('/api/device/login', { machine_id: machineId });

    if (res.code === 0 && res.data) {
      if (!res.data.allowed) {
        const reason = res.data.reason || 'unknown';
        const message = res.data.message || '设备登录被拒绝';

        if (reason === 'expired') {
          // 过期 → 显示登录页 + 激活码入口
          createLoginOverlay();
          document.getElementById('auth-expired-info').style.display = 'block';
          const info = getUserInfo();
          document.getElementById('auth-phone').value = info.activation_code || info.phone || info.username || '';
          showAuthError(_authT('err_expired_renew'));
          // 显示激活码表单
          window.__showActivate();
          return false;
        }

        if (reason === 'force_logout') {
          showAuthError(_authT('err_forced_offline'));
          clearAuth();
          createLoginOverlay();
          return false;
        }

        if (reason === 'device_limit') {
          showAuthError(message);
          return { ok: false, reason: 'device_limit', message };
        }

        if (reason === 'blocked') {
          showAuthError(message);
          clearAuth();
          createLoginOverlay();
          return false;
        }

        showAuthError(message);
        return false;
      }

      if (res.data.kicked_other) {
        console.log('[Auth] Kicked other device');
      }

      // 设备登录成功 → 校验授权
      const valid = await checkLicense();
      if (valid) {
        addLogoutButton();
        _notifyBackendUserSwitch();  // 通知后端切换用户配置
        startHeartbeat();
        startForceSyncPolling();
        // 登录成功后立即拉取一次公告（不等60秒心跳）
        _fetchAnnouncementsImmediately();
        // 登录成功后自动检查版本更新（强制更新时会锁死界面）
        if (typeof window.checkForUpdate === 'function') window.checkForUpdate();
        // 显示在线提醒
        _showOnlineToast();
        return true;
      }
      return false;
    }

    // 设备登录失败，降级为普通授权校验
    console.warn('[Auth] Device login failed, fallback to license check');
    const valid = await checkLicense();
    if (valid) {
      addLogoutButton();
      _notifyBackendUserSwitch();  // 通知后端切换用户配置
      startHeartbeat();
      startForceSyncPolling();
      _showOnlineToast();
      return true;
    }
    return false;
  }

  // ========== 授权校验 ==========

  /**
   * 后台检查网络连通性，显示状态提示
   * 非强制模式：检查公共时间API是否可达（有网即可）
   * 强制模式：检查授权服务器是否可达
   */
  async function _checkNetworkAndShowStatus() {
    let hasNetwork = false;
    if (_requireServerConnection) {
      hasNetwork = await isAuthServiceReachable();
      if (!hasNetwork) {
        showAuthError(_authT('err_auth_server'));
      }
    } else {
      // 非强制模式：用公共时间API检测网络
      const t = await _fetchPublicBeijingTime();
      hasNetwork = !!t;
      if (!hasNetwork) {
        showAuthError(_authT('err_no_network'));
      }
    }
    if (hasNetwork) {
      console.log('[Auth] Network check passed');
    }
  }

  async function isAuthServiceReachable() {
    try {
      await fetch(LOCAL_BACKEND + '/api/auth/proxy/api/check_license', {
        method: 'GET',
        headers: { 'Content-Type': 'application/json' },
        signal: AbortSignal.timeout(3000)
      });
      return true;
    } catch {
      return false;
    }
  }

  async function checkLicense() {
    const res = await apiGet('/api/check_license');

    // 401 = token 已失效，必须重新登录，不允许走离线/宽限期逻辑
    if (res && res.code === -401) {
      console.error('[Auth] Token invalid (401), forcing re-login');
      clearAuth();
      createLoginOverlay();
      showAuthError(res.detail || '登录已过期，请重新登录');
      return false;
    }

    if (!res || res.code === -1) {
      // 服务器不可达
      if (_requireServerConnection) {
        // 强制模式：检查宽限期
        if (_isWithinGracePeriod()) {
          console.log('[Auth] Server unreachable (require mode), but within grace period');
          _showGracePeriodBanner();
          // 用本地缓存验证（需签名有效）
          const localInfo = getUserInfo();
          if (localInfo.expire_at && await _verifyLicenseSignature(localInfo)) {
            const now = _estimateServerTime();
            const expireAt = new Date(localInfo.expire_at).getTime();
            if (expireAt > now) {
              removeLoginOverlay();
              _appendAuditLog('grace_period_active', { mode: 'require', remaining_expire: localInfo.expire_at });
              return true;
            }
          }
        }
        // 宽限期外或本地数据无效
        console.error('[Auth] Server unreachable (require mode), blocking');
        createLoginOverlay();
        showAuthError(res ? (res.detail || '无法连接授权服务器，请检查网络') : '无法连接授权服务器，请检查网络');
        return false;
      }
      // 非强制模式：尝试用公共时间校验本地授权
      console.log('[Auth] Server unreachable, trying public time for license check...');
      const publicTime = await _fetchPublicBeijingTime();
      if (!publicTime) {
        // 连公共时间都拿不到 = 没有网络，检查宽限期
        if (_isWithinGracePeriod()) {
          console.log('[Auth] No network, but within grace period');
          _showGracePeriodBanner();
          const localInfo = getUserInfo();
          if (localInfo.expire_at && await _verifyLicenseSignature(localInfo)) {
            const now = _estimateServerTime();
            const expireAt = new Date(localInfo.expire_at).getTime();
            if (expireAt > now) {
              removeLoginOverlay();
              _appendAuditLog('grace_period_active', { mode: 'non-require', remaining_expire: localInfo.expire_at });
              return true;
            }
          }
        }
        createLoginOverlay();
        showAuthError(_authT('err_no_network'));
        return false;
      }
      _syncServerTime(publicTime);
      // 用校准后的时间检查本地缓存的授权信息
      const localInfo2 = getUserInfo();
      if (!localInfo2.expire_at) {
        createLoginOverlay();
        showAuthError(_authT('err_verify_auth'));
        return false;
      }
      // 验证签名
      if (!await _verifyLicenseSignature(localInfo2)) {
        console.warn('[Auth] Local license data signature mismatch, require server verification');
        createLoginOverlay();
        showAuthError(_authT('err_local_auth'));
        _appendAuditLog('signature_mismatch', { phone: localInfo2.phone || '' });
        return false;
      }
      const now = getServerTime();
      const expireAt = new Date(localInfo2.expire_at).getTime();
      if (expireAt > now) {
        // 本地授权未过期（基于公共北京时间校准）
        console.log('[Auth] Local license still valid (public time), expires:', localInfo2.expire_at);
        removeLoginOverlay();
        return true;
      }
      // 已过期
      console.log('[Auth] Local license expired (public time)');
      createLoginOverlay();
      document.getElementById('auth-expired-info').style.display = 'block';
      document.getElementById('auth-phone').value = localInfo2.activation_code || localInfo2.phone || '';
      showAuthError(_authT('err_expired_renew'));
      window.__showActivate();
      return false;
    }
    if (res.code !== 0) {
      createLoginOverlay();
      showAuthError(res.detail || '授权验证失败，请重新登录');
      return false;
    }
    return await _validateLicenseData(res.data);
  }

  async function _validateLicenseData(d) {
    if (!d) return false;
    // 缓存强制服务器连接配置
    if (d.require_server_connection !== undefined) {
      _requireServerConnection = !!d.require_server_connection;
      console.log('[Auth] require_server_connection:', _requireServerConnection);
    }
    // 同步服务器时间
    if (d.server_time) {
      _syncServerTime(d.server_time);
    }
    if (d.is_valid) {
      removeLoginOverlay();
      _removeGracePeriodBanner();  // 联网成功，移除宽限期提示
      console.log('[Auth] License valid, expires:', d.expire_at, '(' + d.remaining_days + ' days left)');
      // 更新本地用户信息
      const currentInfo = getUserInfo();
      const mergedInfo = { ...currentInfo, ...d };
      saveToken(getToken(), mergedInfo);
      // 保存签名（防篡改）
      _saveLicenseWithSignature(mergedInfo);
      // 动态调整心跳频率
      _adjustHeartbeatInterval(d.remaining_days);
      // 审计日志
      _appendAuditLog('license_valid', { expire_at: d.expire_at, remaining_days: d.remaining_days });
      return true;
    } else {
      createLoginOverlay();
      document.getElementById('auth-expired-info').style.display = 'block';
      const info = getUserInfo();
      document.getElementById('auth-phone').value = info.activation_code || info.phone || info.username || '';
      showAuthError(_authT('err_expired_renew'));
      // 显示激活码续期表单
      window.__showActivate();
      _appendAuditLog('license_expired', { expire_at: d.expire_at });
      return false;
    }
  }

  // ========== 心跳机制 ==========

  let heartbeatTimer = null;
  let heartbeatRunning = false;

  // 当前心跳间隔（默认使用本地常量，登录/心跳时从服务器获取后更新）
  // 注意：_currentHeartbeatInterval 已在文件顶部（约300行）声明，此处仅做初始值同步
  if (!_currentHeartbeatInterval) {
    _currentHeartbeatInterval = _serverHeartbeatIntervalMs || HEARTBEAT_INTERVAL_MS;
  }

  function startHeartbeat() {
    if (heartbeatTimer) return;
    heartbeatRunning = true;
    console.log('[Auth] Heartbeat started, interval:', _currentHeartbeatInterval, 'ms');

    // 立即发一次
    doHeartbeat();

    // 定时发送（使用动态间隔）
    heartbeatTimer = setInterval(() => {
      if (heartbeatRunning) doHeartbeat();
    }, _currentHeartbeatInterval);
  }

  function stopHeartbeat() {
    heartbeatRunning = false;
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    console.log('[Auth] Heartbeat stopped');
    stopForceSyncPolling();
  }

  // ========== 强制同步轮询（管理员"立即触发心跳"用） ==========
  // 服务端设置 force_sync 标记后，客户端通过短间隔轮询检测到并立即执行完整心跳校验
  var _forceSyncTimer = null;
  const FORCE_SYNC_POLL_INTERVAL_MS = 30000;  // 每30秒查一次

  async function checkForceSyncFlag() {
    try {
      const controller = new AbortController();
      const tid = setTimeout(() => controller.abort(), 5000);
      const res = await fetch(LOCAL_BACKEND + '/api/auth/proxy/api/heartbeat_sync_flag', {
        signal: controller.signal
      });
      clearTimeout(tid);
      if (!res.ok) return false;
      const data = await res.json();
      return !!(data && data.data && data.data.force_sync);
    } catch (e) {
      // 静默失败，不影响正常使用
      return false;
    }
  }

  async function ackForceSync() {
    try {
      fetch(LOCAL_BACKEND + '/api/auth/proxy/api/heartbeat_sync_ack', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      }).catch(() => {});
    } catch (e) { /* ignore */ }
  }

  function startForceSyncPolling() {
    stopForceSyncPolling();
    _forceSyncTimer = setInterval(async () => {
      if (!getToken()) { stopForceSyncPolling(); return; }
      const needSync = await checkForceSyncFlag();
      if (needSync) {
        console.log('[Auth] Force sync flag detected, executing immediate heartbeat...');
        ackForceSync();  // 先确认收到
        await doHeartbeat();  // 等心跳完成
        // 无论事件链是否通畅，直接强制刷新等级UI
        console.log('[Auth] Force sync heartbeat done, forcing UI refresh');
        setTimeout(function() {
          window.dispatchEvent(new CustomEvent('auth-state-changed'));
          if (typeof window.applyFeatureTier === 'function') {
            window.applyFeatureTier();
          }
        }, 600);
      }
    }, FORCE_SYNC_POLL_INTERVAL_MS);
    console.log('[Auth] Force sync polling started, interval:', FORCE_SYNC_POLL_INTERVAL_MS, 'ms');
  }

  function stopForceSyncPolling() {
    if (_forceSyncTimer) {
      clearInterval(_forceSyncTimer);
      _forceSyncTimer = null;
    }
  }

  async function doHeartbeat() {
    const token = getToken();
    if (!token) {
      console.log('[Auth] No token, stopping heartbeat');
      stopHeartbeat();
      return;
    }

    try {
      const machineId = getVerifiedMachineId();
      const res = await apiCall('/api/heartbeat', { machine_id: machineId });

      // 401 = token 已失效，立即强制重新登录，不允许任何宽限期
      if (res && res.code === -401) {
        console.error('[Auth] Heartbeat: token invalid (401), forcing re-login');
        stopHeartbeat();
        clearAuth();
        createLoginOverlay();
      showAuthError(_authT('err_session_expired'));
        _appendAuditLog('heartbeat_token_invalid', {});
        return;
      }

      if (!res || res.code === -1) {
        // 网络错误
        if (_requireServerConnection) {
          // 强制模式：检查宽限期
          if (_isWithinGracePeriod()) {
            console.warn('[Auth] Heartbeat failed (require mode), within grace period');
            _showGracePeriodBanner();
            _appendAuditLog('heartbeat_grace', { mode: 'require' });
            return;  // 宽限期内继续运行
          }
          console.warn('[Auth] Heartbeat failed (require mode), grace period expired, blocking');
          stopHeartbeat();
          createLoginOverlay();
          showAuthError(res ? (res.detail || '无法连接授权服务器，请检查网络') : '无法连接授权服务器，请检查网络');
          _appendAuditLog('heartbeat_blocked', { mode: 'require', reason: 'grace_expired' });
          return;
        }
        // 非强制模式：尝试公共时间同步
        console.warn('[Auth] Heartbeat server unreachable, trying public time sync...');
        const publicTime = await _fetchPublicBeijingTime();
        if (publicTime) {
          _syncServerTime(publicTime);
          _removeGracePeriodBanner();  // 有公共时间源，不算断网
          console.log('[Auth] Heartbeat: time re-synced from public API');
        } else {
          // 连公共时间都拿不到 = 完全没网
          if (_isWithinGracePeriod()) {
            console.warn('[Auth] Heartbeat: no network, within grace period');
            _showGracePeriodBanner();
            _appendAuditLog('heartbeat_grace', { mode: 'non-require' });
            return;
          }
          console.warn('[Auth] Heartbeat: no network at all, grace expired, blocking');
          stopHeartbeat();
          createLoginOverlay();
          showAuthError(_authT('err_network_grace'));
          _appendAuditLog('heartbeat_blocked', { mode: 'non-require', reason: 'no_network_grace_expired' });
          return;
        }
        return;
      }

      // 心跳成功 → 移除宽限期提示
      _removeGracePeriodBanner();

      if (res.code === 0 && res.data) {
        const d = res.data;

        // 1. 强制下线 / 被踢
        if (!d.allowed && d.force_logout) {
          console.warn('[Auth] Force logout:', d.message);
          stopHeartbeat();
          clearAuth();
          createLoginOverlay();
          showAuthError(d.message || _authT('err_forced_offline2'));
          _appendAuditLog('force_logout', { message: d.message });
          return;
        }

        // 2. 不被允许（过期等非强制原因）
        if (!d.allowed) {
          console.warn('[Auth] Not allowed:', d.message);
          stopHeartbeat();
          // 重新显示登录页
          removeLoginOverlay(); // 先清除，避免重复
          createLoginOverlay();
          document.getElementById('auth-expired-info').style.display = 'block';
          showAuthError(d.message || _authT('err_auth_invalid'));
          window.__showActivate();
          _appendAuditLog('heartbeat_not_allowed', { message: d.message });
          return;
        }

        // 3. 维护模式（只提示，不踢）
        if (d.maintenance) {
          console.warn('[Auth] Maintenance mode:', d.maintenance_message);
          // 可以在 UI 上显示维护提示
          window.__authMaintenance = d.maintenance;
          window.__authMaintenanceMessage = d.maintenance_message;
        } else {
          window.__authMaintenance = false;
          window.__authMaintenanceMessage = '';
        }

        // 4. 更新剩余天数等信息
        if (d.remaining_days !== undefined) {
          window.__authRemainingDays = d.remaining_days;
          // 动态调整心跳频率
          _adjustHeartbeatInterval(d.remaining_days);
        }

        // 4.1 更新强制服务器连接配置
        if (d.require_server_connection !== undefined) {
          _requireServerConnection = !!d.require_server_connection;
        }

        // 4.2 同步服务器时间
        if (d.server_time) {
          _syncServerTime(d.server_time);
        }

        // 4.2.1 从心跳响应获取服务器配置的心跳间隔（单位：分钟 → 毫秒）
        // 注意：服务器存储的是分钟，客户端需要转换为毫秒
        if (d.heartbeat_interval_minutes !== undefined) {
          const newIntervalMs = (d.heartbeat_interval_minutes || 480) * 60 * 1000;
          if (Math.abs(newIntervalMs - _currentHeartbeatInterval) > 5000) {
            // 差异超过5秒才更新（避免频繁重设定时器）
            console.log('[Auth] Server heartbeat interval updated:', (_currentHeartbeatInterval / 1000).toFixed(0), 's ->', (newIntervalMs / 1000).toFixed(0), 's (' + d.heartbeat_interval_minutes + ' min)');
            _currentHeartbeatInterval = newIntervalMs;
            _serverHeartbeatIntervalMs = newIntervalMs;
            // 重启心跳定时器
            if (heartbeatRunning && heartbeatTimer) {
              clearInterval(heartbeatTimer);
              heartbeatTimer = setInterval(() => {
                if (heartbeatRunning) doHeartbeat();
              }, _currentHeartbeatInterval);
            }
          }
        }

        // 4.3 更新本地缓存签名 + 用户信息
        if (d.expire_at) {
          const currentInfo = getUserInfo();
          const mergedInfo = { ...currentInfo, ...d };
          _saveLicenseWithSignature(mergedInfo);
          localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(mergedInfo));
        }

        // 4.4 检查功能等级是否变化（独立于 expire_at，确保任何心跳都能检测等级变更）
        if (d.feature_tier) {
          const currentInfo = getUserInfo();
          const oldTier = currentInfo.feature_tier || 'basic';
          const newTier = d.feature_tier;
          if (oldTier !== newTier) {
            console.log('[Auth] Feature tier changed:', oldTier, '->', newTier);
            const mergedInfo = { ...currentInfo, feature_tier: newTier };
            localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(mergedInfo));
            _saveLicenseWithSignature(mergedInfo);
            window.dispatchEvent(new CustomEvent('auth-state-changed'));
            if (typeof window.applyFeatureTier === 'function') {
              window.applyFeatureTier();
            }
          }
        }

        // 5. 处理公告（传入完整列表，弹窗显示全部）
        if (d.announcements && d.announcements.length > 0) {
          window.__authAnnouncements = d.announcements;
          _showAnnouncementDialog(d.announcements);
        }

        // 6. 处理强制心跳同步（管理员点击"立即触发"时）
        if (d.force_sync) {
          console.log('[Auth] Force sync received from server, triggering immediate re-check...');
          // 通知服务器已收到
          apiCall('/api/heartbeat_sync_ack', {}).catch(() => {});
          // 立即再发一次心跳以获取最新状态（延迟500ms避免过于频繁）
          setTimeout(() => {
            if (heartbeatRunning) doHeartbeat();
          }, 500);
        }
      }
    } catch (e) {
      console.error('[Auth] Heartbeat error:', e);
    }
  }

  function _showAnnouncementDialog(announcements) {
    if (!announcements || announcements.length === 0) return;
    // 去重：同一批公告 ID 集合已经显示过就不再弹
    const ids = announcements.map(a => a.id).sort().join(',');
    const shownKey = 'auth_announcement_shown_' + ids;
    if (sessionStorage.getItem(shownKey)) return;
    sessionStorage.setItem(shownKey, '1');

    // 移除已有的公告弹窗
    const existing = document.getElementById('auth-announcement-dialog');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'auth-announcement-dialog';
    overlay.style.cssText = `
      position: fixed; inset: 0; z-index: 999991;
      background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      animation: auth-fadeIn 0.2s ease;
      -webkit-app-region: no-drag;
    `;

    const listHtml = announcements.map((a, i) => {
      const typeEmoji = { notice: '📢', maintenance: '🔧', update: '🔄' };
      const emoji = typeEmoji[a.type] || '📢';
      const titleHtml = `<div style="font-size:16px;font-weight:600;margin-bottom:8px;">${emoji} ${_escHtml(a.title)}</div>`;
      const contentHtml = a.content ? `<div style="font-size:14px;color:rgba(255,255,255,0.8);line-height:1.6;margin-bottom:${i < announcements.length - 1 ? '16px' : '0'};white-space:pre-wrap;word-break:break-word;">${_escHtml(a.content)}</div>` : '';
      const divider = i < announcements.length - 1 ? `<div style="border-top:1px solid rgba(255,255,255,0.15);margin:16px 0;"></div>` : '';
      return titleHtml + contentHtml + divider;
    }).join('');

    overlay.innerHTML = `
      <div style="
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        border: 1px solid rgba(255,255,255,0.1); border-radius: 16px;
        padding: 28px 32px; color: #fff; max-width: 480px; width: 90%;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5); max-height: 80vh; overflow-y: auto;
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
      ">
        <div style="font-size:13px;color:rgba(255,255,255,0.5);margin-bottom:16px;">系统公告</div>
        ${listHtml}
        <div style="margin-top:20px;text-align:center;">
          <button id="auth-announcement-close-btn" style="
            padding: 10px 48px; border: none; border-radius: 10px;
            background: linear-gradient(135deg, #667eea, #764ba2);
            color: #fff; font-size: 15px; font-weight: 600; cursor: pointer;
            transition: opacity 0.2s;
          ">我知道了</button>
        </div>
      </div>
    `;

    // 淡入动画
    const styleTag = document.createElement('style');
    styleTag.textContent = '@keyframes auth-fadeIn { from { opacity: 0; } to { opacity: 1; } }';
    overlay.prepend(styleTag);

    // 关闭逻辑：只能手动关闭
    const close = () => {
      overlay.style.opacity = '0';
      overlay.style.transition = 'opacity 0.2s';
      setTimeout(() => overlay.remove(), 200);
    };
    overlay.querySelector('#auth-announcement-close-btn').onclick = close;

    document.body.appendChild(overlay);
  }

  function _escHtml(str) {
    const div = document.createElement('div');
    div.textContent = str || '';
    return div.innerHTML;
  }

  /** 关闭程序（Electron 环境） */
  function _closeApp() {
    if (window.electronAPI && window.electronAPI.closeWindow) {
      window.electronAPI.closeWindow();
    } else {
      try { window.close(); } catch (e) {}
    }
  }

  /** 邀请码弹窗 — 显示专属邀请码和邀请统计 */
  function _showInviteCodeDialog() {
    const existing = document.getElementById('auth-invite-dialog');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'auth-invite-dialog';
    overlay.style.cssText = `
      position: fixed; inset: 0; z-index: 999991;
      background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      animation: auth-fadeIn 0.2s ease;
      -webkit-app-region: no-drag;
    `;
    overlay.innerHTML = `
      <div style="
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        border: 1px solid rgba(255,255,255,0.1); border-radius: 16px;
        padding: 28px 32px; color: #fff; max-width: 400px; width: 90%;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
      ">
        <div style="font-size:18px;font-weight:600;margin-bottom:8px;">🎁 我的邀请码</div>
        <div style="font-size:14px;color:rgba(255,255,255,0.5);margin-bottom:20px;">分享给好友，双方都能获得奖励天数</div>
        <div id="auth-invite-content">
          <div style="text-align:center;padding:20px;color:rgba(255,255,255,0.4);">加载中...</div>
        </div>
        <div style="margin-top:16px;text-align:center;">
          <button id="auth-invite-dialog-close" style="
            padding: 10px 48px; border: none; border-radius: 10px;
            background: rgba(255,255,255,0.08); color: rgba(255,255,255,0.6);
            font-size: 14px; cursor: pointer; transition: background 0.2s;
          ">关闭</button>
        </div>
      </div>
    `;

    const close = () => {
      overlay.style.opacity = '0';
      overlay.style.transition = 'opacity 0.2s';
      setTimeout(() => overlay.remove(), 200);
    };
    overlay.querySelector('#auth-invite-dialog-close').onclick = close;
    overlay.addEventListener('click', function(e) { if (e.target === overlay) close(); });

    document.body.appendChild(overlay);

    // 异步拉取用户信息
    (async () => {
      try {
        // 并行拉取用户信息和邀请奖励天数配置
        const [infoRes, cfgRes] = await Promise.all([
          apiGet('/api/user/info'),
          apiGet('/api/security/config').catch(() => null),
        ]);
        const content = document.getElementById('auth-invite-content');
        if (!content) return;
        if (infoRes && infoRes.code === 0 && infoRes.data && infoRes.data.user) {
          const user = infoRes.data.user;
          const code = user.invite_code || '暂无';
          const count = user.invite_count || 0;
          // 从服务端配置读取邀请奖励天数，默认2天
          let rewardDays = 2;
          if (cfgRes && cfgRes.code === 0 && cfgRes.data && cfgRes.data.invite_reward_days) {
            rewardDays = parseInt(cfgRes.data.invite_reward_days, 10) || 2;
          }
          content.innerHTML = `
            <div style="
              padding: 14px 16px; border: 1px solid rgba(255,255,255,0.12);
              border-radius: 12px; background: rgba(255,255,255,0.06);
              display: flex; align-items: center; justify-content: space-between;
            ">
              <span style="font-family:monospace;font-size:16px;font-weight:600;letter-spacing:1px;">${code}</span>
              <button id="auth-invite-copy-btn" style="
                padding: 6px 14px; border: none; border-radius: 8px;
                background: linear-gradient(135deg, #667eea, #764ba2);
                color: #fff; font-size: 13px; cursor: pointer;
              ">复制</button>
            </div>
            <div style="margin-top:16px;display:flex;gap:12px;">
              <div style="flex:1;padding:12px;border-radius:10px;background:rgba(255,255,255,0.04);text-align:center;">
                <div style="font-size:24px;font-weight:700;color:#4ade80;">${count}</div>
                <div style="font-size:12px;color:rgba(255,255,255,0.4);margin-top:4px;">已邀请人数</div>
              </div>
              <div style="flex:1;padding:12px;border-radius:10px;background:rgba(255,255,255,0.04);text-align:center;">
                <div style="font-size:24px;font-weight:700;color:#667eea;">+${rewardDays}天</div>
                <div style="font-size:12px;color:rgba(255,255,255,0.4);margin-top:4px;">每邀请一人奖励</div>
              </div>
            </div>
            <div style="margin-top:14px;font-size:12px;color:rgba(255,255,255,0.3);text-align:center;line-height:1.6;">
              好友注册时填写你的邀请码，双方各获得 ${rewardDays} 天使用时长
            </div>
          `;
          document.getElementById('auth-invite-copy-btn').onclick = function() {
            navigator.clipboard.writeText(code).then(() => {
              this.textContent = '已复制';
              this.style.background = 'rgba(74,222,128,0.3)';
              setTimeout(() => { this.textContent = '复制'; this.style.background = 'linear-gradient(135deg, #667eea, #764ba2)'; }, 1500);
            }).catch(() => {
              // fallback
              const ta = document.createElement('textarea');
              ta.value = code; document.body.appendChild(ta);
              ta.select(); document.execCommand('copy');
              document.body.removeChild(ta);
              this.textContent = '已复制';
              setTimeout(() => { this.textContent = '复制'; }, 1500);
            });
          };
        } else {
          content.innerHTML = '<div style="text-align:center;padding:20px;color:rgba(255,255,255,0.4);">' + _authT('msg_fetch_failed') + '</div>';
        }
      } catch (e) {
        const content = document.getElementById('auth-invite-content');
        if (content) content.innerHTML = '<div style="text-align:center;padding:20px;color:rgba(255,255,255,0.4);">网络错误</div>';
      }
    })();
  }

  /** 激活码/邀请码 输入弹窗（登录后可随时使用）
   *  智能识别：输入时长型激活码 → 调用 /api/activate 续期
   *            输入他人邀请码   → 调用 /api/user/redeem_invite 兑换奖励
   */
  function _showActivateCodeDialog() {
    const existing = document.getElementById('auth-activate-dialog');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'auth-activate-dialog';
    overlay.style.cssText = `
      position: fixed; inset: 0; z-index: 999991;
      background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      animation: auth-fadeIn 0.2s ease;
      -webkit-app-region: no-drag;
    `;
    overlay.innerHTML = `
      <div style="
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        border: 1px solid rgba(255,255,255,0.1); border-radius: 16px;
        padding: 24px 28px; color: #fff; max-width: 420px; width: 90%;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5);
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif;
      ">
        <div style="font-size:17px;font-weight:600;margin-bottom:6px;">${_authT('activate_dialog_title')}</div>
        <div style="font-size:12px;color:rgba(255,255,255,0.5);margin-bottom:12px;">${_authT('activate_dialog_desc')}</div>
        <div style="font-size:11.5px;color:rgba(251,191,36,0.75);margin-bottom:14px;padding:7px 10px;background:rgba(251,191,36,.07);border-radius:8px;border:1px solid rgba(251,191,36,.12);line-height:1.6;">
          💡 支持两种输入：<br>
          <span style="color:rgba(255,255,255,0.65);">① 时长型激活码</span> — 延长使用时间 / 升级版本<br>
          <span style="color:rgba(255,255,255,0.65);">② 他人邀请码</span> — 双方各获奖励天数
        </div>
        <div class="auth-field">
          <input type="text" id="auth-dialog-activate-code" placeholder="${_authT('activate_code_placeholder')}" autocomplete="off" style="text-transform:none;font-family:monospace;font-size:14px;letter-spacing:0.3px;">
        </div>
        <div id="auth-activate-dialog-msg" style="min-height:20px;margin-top:8px;font-size:13px;"></div>
        <div style="margin-top:14px;display:flex;gap:10px;">
          <button id="auth-activate-dialog-cancel" style="
            flex:1; padding: 9px; border: none; border-radius: 10px;
            background: rgba(255,255,255,0.08); color: rgba(255,255,255,0.6);
            font-size: 14px; cursor: pointer; transition: background 0.2s;
          ">${_authT('activate_dialog_cancel')}</button>
          <button id="auth-activate-dialog-submit" style="
            flex:1; padding: 9px; border: none; border-radius: 10px;
            background: linear-gradient(135deg, #667eea, #764ba2);
            color: #fff; font-size: 14px; font-weight: 600; cursor: pointer;
            transition: opacity 0.2s;
          ">${_authT('activate_dialog_submit')}</button>
        </div>
      </div>
    `;

    const close = () => {
      overlay.style.opacity = '0';
      overlay.style.transition = 'opacity 0.2s';
      setTimeout(() => overlay.remove(), 200);
    };

    const msgEl = () => document.getElementById('auth-activate-dialog-msg');
    const submitBtn = overlay.querySelector('#auth-activate-dialog-submit');

    overlay.querySelector('#auth-activate-dialog-cancel').onclick = close;
    overlay.addEventListener('click', function(e) { if (e.target === overlay) close(); });

    /** 判断输入内容更像邀请码还是激活码 */
    function _detectCodeType(raw) {
      const code = raw.trim();
      if (!code) return null;
      // 账号型激活码特征: 纯数字9位 (最精确，优先匹配)
      if (/^\d{9}$/.test(code)) return 'account';
      // 时长型激活码特征: XXXXX-XXXXX-... (含多个连字符分段, 全大写+数字)
      const dashes = (code.match(/-/g) || []).length;
      if (dashes >= 5 && code.replace(/-/g, '').length >= 30) return 'time';
      // 邀请码特征: token_urlsafe 格式 (约28-36位, 大小写字母+数字混合, 含小写字母是关键标志)
      // 激活码通常全大写，邀请码(base64url)必含小写字母
      if (code.length >= 28 && code.length <= 36 && /[a-z]/.test(code)) return 'invite';
      // 默认当激活码
      return 'activate';
    }

    async function doActivate() {
      const rawCode = document.getElementById('auth-dialog-activate-code').value.trim();
      if (!rawCode) { msgEl().innerHTML = '<span style="color:#fca5a5;">' + _authT('err_input_code') + '</span>'; return; }

      submitBtn.disabled = true;
      submitBtn.textContent = _authT('activating_btn');

      try {
        const detectedType = _detectCodeType(rawCode);
        let res;

        if (detectedType === 'invite') {
          // --- 邀请码兑换 ---
          msgEl().innerHTML = '<span style="color:#fbbf24;">⏳ 正在兑换邀请码...</span>';
          res = await apiCall('/api/user/redeem_invite', { invite_code: rawCode });
        } else {
          // --- 激活码续期 (时长型 or 其他都走这里) ---
          msgEl().innerHTML = '<span style="color:#fbbf24;">⏳ 正在验证激活码...</span>';
          const upperCode = rawCode.toUpperCase();
          res = await apiCall('/api/activate', { code: upperCode });
        }

        if (res.code === 0) {
          msgEl().innerHTML = '<span style="color:#4ade80;">✅ ' + (res.msg || _authT('msg_activate_success')) + '</span>';
          setTimeout(() => close(), 1500);
          // 成功后刷新账号面板信息（到期时间等会变）
          setTimeout(function() {
            if (typeof window.loadUserPanel === 'function') window.loadUserPanel();
            if (typeof window.checkLicense === 'function') window.checkLicense();
          }, 1600);
        } else {
          msgEl().innerHTML = '<span style="color:#fca5a5;">❌ ' + (res.detail || _authT('msg_activate_failed')) + '</span>';
        }
      } catch (e) {
        msgEl().innerHTML = '<span style="color:#fca5a5;">' + _authT('msg_network_retry') + '</span>';
      }

      submitBtn.disabled = false;
      submitBtn.textContent = _authT('activate_dialog_submit');
    }

    submitBtn.onclick = doActivate;

    document.body.appendChild(overlay);

    // 自动聚焦 + 回车提交
    requestAnimationFrame(function() {
      var input = document.getElementById('auth-dialog-activate-code');
      if (input) {
        input.focus();
        input.addEventListener('keydown', function(e) { if (e.key === 'Enter') doActivate(); });
      }
    });
  }

  /** 登录成功后立即拉取一次公告，不等心跳 */
  async function _fetchAnnouncementsImmediately() {
    try {
      const res = await apiGet('/api/announcements');
      if (res && res.code === 0 && res.data && res.data.announcements && res.data.announcements.length > 0) {
        window.__authAnnouncements = res.data.announcements;
        _showAnnouncementDialog(res.data.announcements);
      }
    } catch (e) {
      console.warn('[Auth] Failed to fetch announcements:', e);
    }
  }

  // ========== 自动登录 UI ==========

  function createAutoLoginOverlay() {
    const existing = document.getElementById('auth-login-overlay');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'auth-login-overlay';
    overlay.innerHTML = `
      <div class="auth-login-container">
        <div class="auth-login-box">
          <button class="auth-close-btn" id="auth-close-app-btn" title="${_authT('close_app')}">✕</button>
          <h1 class="auth-title">Lin渊Claw</h1>
          <div style="margin-top:28px;text-align:center;color:rgba(255,255,255,0.6);font-size:14px;">
            <span class="auth-loading"></span>
            <span id="auth-auto-login-text" style="margin-left:8px;">${_authT('auto_logging')}</span>
          </div>
          <div id="auth-auto-login-error" class="auth-error" style="display:none;"></div>
          <button class="auth-btn auth-btn-primary" id="auth-auto-login-retry-btn"
            style="display:none;margin-top:20px;" onclick="window.__authCancelAutoLogin()">${_authT('manual_login_btn')}</button>
        </div>
      </div>
    `;
    // 复用登录页的样式（只注入一次）
    ensureAuthStyles();
    document.body.appendChild(overlay);
    document.body.style.overflow = 'hidden';

    // 锁定窗口大小为 400×600（Electron 环境）
    if(window.electronAPI && window.electronAPI.lockWindow) window.electronAPI.lockWindow();

    // 关闭按钮：关闭程序
    const closeBtn = document.getElementById('auth-close-app-btn');
    if (closeBtn) {
      closeBtn.onclick = function() { _closeApp(); };
    }
  }

  function setAutoLoginError(msg) {
    const el = document.getElementById('auth-auto-login-error');
    const btn = document.getElementById('auth-auto-login-retry-btn');
    const text = document.getElementById('auth-auto-login-text');
    if (el) { el.textContent = msg; el.style.display = 'block'; }
    if (btn) btn.style.display = 'block';
    if (text) text.textContent = _authT('auto_login_failed');
  }

  /** 用户点击"手动登录"按钮 — 切换到完整登录表单 */
  window.__authCancelAutoLogin = function() {
    const info = getUserInfo();
    createLoginOverlay();
    const code = info.activation_code || info.phone || '';
    if (code) {
      document.getElementById('auth-phone').value = code;
    }
  };

  // ========== 主入口 ==========

  /**
   * 判断是否可以自动登录（记住登录）：
   * 1. token 存在
   * 2. token 绑定的设备 = 当前设备（换电脑不能自动登录）
   * 3. 距离上次手动输密码 <= forceReLoginDays 天（超时强制重登）
   */
  function canAutoLogin(forceReLoginDays) {
    if (!isTokenBoundToCurrentDevice()) {
      console.log('[Auth] Token not bound to current device, need manual login');
      return false;
    }
    const lastPwdTime = getLastManualLoginTime();
    if (!lastPwdTime) {
      console.log('[Auth] No manual login record, need manual login');
      return false;
    }
    // 使用校准后的服务器时间，防止用户篡改本地时间
    const now = getServerTime();
    const elapsedMs = now - lastPwdTime;
    const maxMs = forceReLoginDays * 24 * 60 * 60 * 1000;
    if (elapsedMs > maxMs) {
      console.log('[Auth] Force re-login: ' + Math.floor(elapsedMs / (24*60*60*1000)) + ' days since last manual login (max: ' + forceReLoginDays + ')');
      return false;
    }
    return true;
  }

  async function init() {
    // ===== 本地开发模式：后端未配置授权服务器时跳过登录 =====
    // 仅当后端确认「源码运行 + 未配置 LYCLAW_AUTH_SERVER」时生效；
    // 打包版和已配置授权服务器的环境不受影响。
    try {
      const stRes = await fetch(LOCAL_BACKEND + '/api/auth/config-status', {
        signal: AbortSignal.timeout(2000)
      });
      const st = await stRes.json();
      if (st && st.dev === true && st.configured === false) {
        console.log('[Auth] Auth server not configured (local dev), skipping login');
        // 本地开发环境没有授权服务器，默认给 Pro 权限，方便调试 Pro 功能。
        // 注意：这只是本地开发绕过，不是真实授权。
        try {
          const _info = getUserInfo();
          if (!_info.feature_tier) {
            _info.feature_tier = 'premium';
            localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(_info));
          }
        } catch (_) { /* 忽略存储异常 */ }
        _appendAuditLog('auth_skip_local_dev', {});
        removeLoginOverlay();
        return;
      }
    } catch (_) { /* 状态接口不可用时走原登录流程 */ }

    // 检查强制退出标记（防止退出后 auto-login 又自动登录）
    if (sessionStorage.getItem('linyuanclaw_force_logout')) {
      sessionStorage.removeItem('linyuanclaw_force_logout');
      clearAuth();
      console.log('[Auth] Force logout detected, showing login page');
      createLoginOverlay();
      _checkNetworkAndShowStatus();
      return;
    }

    _appendAuditLog('app_start', { has_token: !!getToken() });
    const token = getToken();

    // ===== 无 token → 显示登录页，后台检查网络 =====
    if (!token) {
      console.log('[Auth] No token found, showing login immediately');
      createLoginOverlay();
      // 后台检查网络连通性：必须联网才能使用
      _checkNetworkAndShowStatus();
      return;
    }

    // ===== 有 token → 先显示自动登录界面，再验证 =====
    const reachable = await isAuthServiceReachable();
    if (!reachable) {
      console.error('[Auth] Auth service unreachable');
      clearAuth();
      createLoginOverlay();
      showAuthError(_authT('err_auth_not_started'));
      return;
    }

    // 获取强制重登天数 + 确保时间已校准
    // 时间校准策略：先尝试服务器，非强制模式下回退到公共北京时间API
    let forceReLoginDays = DEFAULT_FORCE_RELOGIN_DAYS;
    try {
      const cfgRes = await apiGet('/api/user/auto_login_policy');
      if (cfgRes && cfgRes.code === 0) {
        if (cfgRes.data && cfgRes.data.force_relogin_days) {
          forceReLoginDays = cfgRes.data.force_relogin_days;
        }
        // 服务器可达时同步服务器时间
        if (cfgRes.data && cfgRes.data.server_time) {
          _syncServerTime(cfgRes.data.server_time);
          console.log('[Auth] Time synced from auth server');
        }
      }
    } catch (_) { /* 使用默认值 */ }

    // 如果服务器没拿到时间，非强制模式下尝试公共时间
    if (_serverTimeOffsetMs === 0 && !_requireServerConnection) {
      const publicTime = await _fetchPublicBeijingTime();
      if (publicTime) {
        _syncServerTime(publicTime);
        console.log('[Auth] Time synced from public Beijing time API');
      }
    }

    // 没有网络 = 没有任何时间源 = 不能使用
    if (_serverTimeOffsetMs === 0) {
      console.error('[Auth] No time source available (no network)');
      clearAuth();
      createLoginOverlay();
      showAuthError(_authT('err_no_network_time'));
      return;
    }

    const autoLogin = canAutoLogin(forceReLoginDays);

    if (!autoLogin) {
      // 不能自动登录 → 显示完整登录页，但预填激活码方便用户
      console.log('[Auth] Cannot auto-login, showing manual login form');
      const info = getUserInfo();
      createLoginOverlay();
      const savedCode = info.activation_code || info.phone || '';
      if (savedCode) {
        document.getElementById('auth-phone').value = savedCode;
      }
      return;
    }

    // ===== 可以自动登录 =====
    console.log('[Auth] Auto-login allowed, verifying token...');
    createAutoLoginOverlay();

    const deviceOk = await deviceLogin();
    if (deviceOk !== true) {
      // deviceLogin 内部已处理（可能 token 已失效、设备超限等）
      // 如果有具体错误消息就用具体的，否则显示通用提示
      const errMsg = (deviceOk && deviceOk.message) || '登录信息已过期，请重新登录';
      setAutoLoginError(errMsg);
      return;
    }

    // 自动登录成功！
    console.log('[Auth] Auto-login success');
    _notifyBackendUserSwitch();  // 通知后端切换用户配置
    // 自动登录成功后立即拉取公告
    _fetchAnnouncementsImmediately();
    // 自动登录成功后自动检查版本更新（强制更新时会锁死界面）
    if (typeof window.checkForUpdate === 'function') window.checkForUpdate();
  }

  // 在 boot() 之前执行
  window.__authInitPromise = init();

  // 暴露心跳控制给主程序
  window.__authStopHeartbeat = stopHeartbeat;
  window.__authStartHeartbeat = startHeartbeat;
  window.__authGetMachineId = getMachineId;
  window.__authGetToken = getToken;
  window.__authShowActivateCodeDialog = _showActivateCodeDialog;
  window.__authShowLogoutDialog = _showLogoutDialog;
  window.__authShowInviteCodeDialog = _showInviteCodeDialog;

  // 暴露功能权限等级查询
  window.__authGetFeatureTier = function() {
    return getUserInfo().feature_tier || 'basic';
  };
  window.__authIsPremium = function() {
    return window.__authGetFeatureTier() === 'premium';
  };

})();
