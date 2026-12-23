let csrf = '';
const errors = {
  listener_retry: '暂时无法读取频道，将在下一轮自动重试。',
  write_session: '无法保存登录信息，请检查状态目录和密钥权限。',
  invalid_task: '请检查频道、消息 ID 和任务类型。',
  incomplete_credentials: '请填写 API ID 和 API Hash。',
  stats_unavailable: '临时存储不可用，暂时无法统计任务的累计字节数。',
  aligo_unavailable: '未安装 Aligo。请安装 aligo 后重启，或选择 Rclone。',
  invalid_remote: '网盘目标路径无效。',
  unknown_task: '该任务已被移除。',
  task_expired: '任务记录已移除，本次没有重新执行。请先核对结果。',
  idempotency_conflict: '同一请求已提交，请检查当前任务。',
  album_pending: '相册还在上传，稍后继续处理。',
  wrong_secret: '管理密码不正确，请重试。',
  too_many_attempts: '尝试次数过多，请稍后再试。',
  csrf: '页面凭证已失效，请重新解锁。',
  invalid_origin: '来源未通过验证。请检查访问地址和 HTTPS 反向代理。',
  session_limit: '管理会话已达上限，请稍后重试。',
  unlock_required: '请重新解锁管理页面。',
  connection_lost: '连接已中断，请检查网络或代理后重试。',
  login_timeout: '登录已超时，请重新发起。',
  login_busy: '请先结束正在进行的登录。',
  login_unavailable: '稍后再试，或重新载入登录状态。',
  profile_exists: '已有登录信息，正在重新连接。',
  profile_in_use: '凭证正由其他实例使用。',
  account_mismatch: '当前账号和绑定的用户 ID 不匹配。',
  phone_invalid: '请输入有效的国际电话号码。',
  phone_banned: '该手机号无法登录，请在 Telegram 官方客户端核实。',
  phone_flood: '该号码暂时无法再次请求验证码。',
  api_invalid: '请检查 Telegram API ID 和 API Hash。',
  api_restricted: '此应用凭证受限，请在 Telegram 开发者页面核实。',
  code_expired: '验证码已过期，请重新登录。',
  wrong_code: '验证码不正确，请重新输入。',
  wrong_password: '两步验证密码不正确，请重试。',
  password_expired: '验证已过期，请重新输入密码。',
  resend_unavailable: '暂时无法重发，请等待下一次重发机会。',
  payment_required: 'Telegram 要求在官方客户端完成付费验证。',
  signup_required: '请先使用 Telegram 官方客户端注册账号。',
  unsupported_code_delivery: '此验证方式需要使用 Telegram 官方客户端。',
  qr_expired: '二维码已失效，请重新获取。',
  invalid_qr: '二维码无效，请重新申请。',
  qr_used: '二维码已被使用，请重新申请。',
  flood_wait: 'Telegram 要求稍后再试。',
  transport_flood: '连接频率受限，请稍后再试。',
  stale_attempt: '这一步已失效，请以最新登录状态为准。',
  network: '无法连接 Telegram，请检查网络或代理。',
  transport: '连接异常，请检查代理后重试。',
  rpc_timeout: 'Telegram 响应超时，请重试。',
  invalid_login: '请确认登录信息。',
  proxy_auth: '代理认证失败，请检查凭证。',
  proxy_unreachable: '无法连接代理服务器。',
  invalid_proxy: '请检查代理地址、端口和身份验证。',
  proxy_credentials_required: '代理服务器已更改，请重新填写认证信息。',
  yaml_recovery_required: '配置或进度文件需要恢复。请检查持久卷和服务日志，保留原文件及恢复记录。',
  config_conflict: '配置已被其他页面或下载进度更新。请重新载入最新配置后再编辑。',
  invalid_settings: '设置未通过校验，请检查字段格式、代理认证和频道规则。',
  invalid_api_hash: 'API Hash 须为 32 位十六进制字符。',
  short_web_secret: '管理密码至少 12 个字符。',
  invalid_bot_token: '请检查 Bot Token 的格式。',
  missing_bot_token: '请填写 Bot Token。',
  relative_folder_required: '请填写工作目录内的相对路径。绝对路径可在配置文件中设置。',
  account_locked: '已连接时不能更改账号绑定。',
  pending_retries: '请先处理该频道待重试的消息。',
  duplicate_channel: '频道已存在。',
  invalid_range: '消息范围无效。',
  invalid_link: '请输入单条消息的 Telegram 链接。',
  message_unavailable: '找不到这条消息，或当前账号没有访问权限。',
  listener_exists: '此监听已存在。',
  listener_cycle: '不能创建会循环转发的监听规则。',
  listener_blocked: '监听已停止，请核对来源和目标。',
  operation_payload_mismatch:
    '这条消息与已有投递记录冲突，本次未再次发送。请核对目标和原投递方式，勿清空投递记录。',
  invalid_delivery_peer: '此来源或目标不可用。',
  content_protected: '来源内容受保护，无法转发。',
  permission_denied: '当前账号没有目标频道的发送权限。',
  recovery_changed: '来源、附件或保存设置已变化，已阻止自动恢复。请核对当前下载与网盘设置后再重试。',
  recovery_limit: '启动时任务已满。请等其他任务完成后再重试。',
  recovery_storage: '无法保存下载恢复状态。请检查磁盘空间和会话目录权限。',
  download_failed: '下载未完成，请检查网络和存储空间。',
  download_skipped: '消息没有匹配当前下载设置的附件。',
  task_changed: '任务状态已改变，正在更新。',
  queue_full: '运行中的任务较多，请稍后再试。',
  confirmation_required: '需要先确认转发范围和目标。',
  not_ready: '正在准备下载服务。',
  service_busy: '请求超时，请检查任务状态后再操作。',
  request_failed: '无法处理请求，请检查服务状态。',
  operation_failed: '操作未完成，请查看下载器日志。',
};
export function describe(code) {
  return (
    code &&
    (Object.hasOwn(errors, code)
      ? errors[code]
      : /^[a-z_0-9]{1,48}$/.test(code)
        ? '操作未完成（' + code + '）'
        : '暂时无法完成操作。')
  );
}
export async function api(path, body, signal) {
  const requested = performance.now() / 1000;
  let res;
  try {
    res = await fetch('/api/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25000)]) : AbortSignal.timeout(25000),
    });
  } catch {
    throw new Error('connection_lost');
  }
  let result;
  try {
    result = await res.json();
  } catch {
    throw new Error('request_failed');
  }
  if (!result || typeof result !== 'object' || Array.isArray(result)) throw new Error('request_failed');
  if (!res.ok) {
    throw Object.assign(new Error(result.error || 'operation_failed'), { retry: result.retryAfter });
  }
  const record = (value) => value && typeof value === 'object' && !Array.isArray(value);
  const prefs = result.settings;
  if (
    (['session', 'unlock', 'logout'].includes(path) &&
      (typeof result.authenticated !== 'boolean' || typeof result.csrf !== 'string' || !result.csrf)) ||
    (path === 'tasks' &&
      body === undefined &&
      (!Array.isArray(result.jobs) ||
        !Array.isArray(result.samples) ||
        typeof result.paused !== 'boolean' ||
        !result.jobs.every(
          (j) =>
            record(j) &&
            typeof j.id === 'string' &&
            !!j.id &&
            Number.isInteger(j.version) &&
            Array.isArray(j.actions) &&
            ['download', 'forward', 'listen'].includes(j.kind) &&
            ['active', 'paused', 'failure', 'waiting', 'stopped', 'done'].includes(j.state) &&
            ['channel', 'name', 'dest', 'peer'].every((k) => typeof j[k] === 'string') &&
            ['total', 'done', 'rate', 'verified'].every((k) => Number.isFinite(j[k]) && j[k] >= 0),
        ))) ||
    (((path === 'tasks' && body !== undefined) ||
      (path === 'tasks/control' && body?.action === 'retry')) &&
      (typeof result.id !== 'string' || !result.id)) ||
    (path === 'tasks/control' && body?.action !== 'retry' && result.ok !== true) ||
    (path === 'settings' &&
      (!record(prefs) ||
        typeof result.revision !== 'string' ||
        !result.revision ||
        !record(prefs.proxy) ||
        typeof prefs.proxy.scheme !== 'string' ||
        !record(prefs.formats) ||
        !['types', 'dir', 'name', 'chats'].every((key) => Array.isArray(prefs[key])))) ||
    (['state', 'login'].includes(path) && (typeof result.phase !== 'string' || !result.phase))
  )
    throw new Error('request_failed');
  if (result.csrf) csrf = result.csrf;
  if (result.phase) {
    result.requested = requested;
    result.received = performance.now() / 1000;
  }
  return result;
}
