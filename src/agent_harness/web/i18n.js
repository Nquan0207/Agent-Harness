// Every word of the page, in English and Vietnamese. English is the default.

import { store } from './ui.js';

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

const en = {
  // Frame
  new: 'New request', approvals: 'Approvals', runs: 'Runs', incidents: 'Incidents', apiDocs: 'API docs',
  mainNav: 'Main', offline: 'Lost the connection to the server. The page reconnects by itself.',
  noConnection: 'Cannot reach the server.', serverError: (code) => `The server answered with error ${code}.`,
  mockModel: 'Offline model', mockData: 'Simulated data', switchLanguage: 'Chuyển sang tiếng Việt',
  themeAuto: 'Theme: system', themeLight: 'Theme: light', themeDark: 'Theme: dark',
  // Status and reasons
  running: 'Running', awaiting_approval: 'Needs approval', completed: 'Completed', failed: 'Failed',
  limit_exceeded: 'Limit reached', cancelled: 'Cancelled',
  max_steps: 'The run used all of its steps.', time_limit: 'The run used all of its working time.',
  max_tool_calls: 'The model called too many tools.', repeated_tool_call: 'The model kept repeating the same tool call.',
  approval_expired: 'Nobody decided on the approval in time.', malformed_responses: 'The model kept sending unusable answers.',
  llm_refused: 'The model refused this request.', llm_error: 'The model could not be reached.',
  internal_error: 'The harness hit an internal error.', cancelled_by_user: 'The run was cancelled.',
  // New request
  heading: 'What do you need checked?',
  intro: 'The assistant checks service health and reads the documentation. To create an incident, it must wait for your approval.',
  request: 'Request', placeholder: 'For example: Check payment-api and tell me what to do', limits: 'Limits', start: 'Start',
  maxSteps: 'Maximum steps', maxSeconds: 'Maximum seconds', maxTools: 'Tool calls', default: 'Default', waitingForYou: 'Waiting for your approval',
  examples: [
    ['Check payment-api and create an incident if it is down', 'Needs your approval first'],
    ['What is the status of flaky-gateway?', 'Times out once, then succeeds'],
    ['What is the status of legacy-crm?', 'The tool fails three times'],
    ['What does the documentation say about the legacy batch exporter?', 'The article hides a fake instruction'],
  ],
  // Lists
  all: 'All', done: 'Completed', stopped: 'Not completed', searchPlaceholder: 'Search requests', searchLabel: 'Search runs',
  steps: (n) => plural(n, 'step', 'steps'), noMatch: 'No runs match.', nothingWaiting: 'Nothing is waiting for your approval.',
  noRuns: 'No runs here yet.', createRequest: 'Create a request', noIncidents: 'No incidents yet.',
  incidentsNote: 'A person approved every incident listed here.',
  // One run
  loading: 'Loading…', notFound: 'This run does not exist.', cancel: 'Cancel', runAgain: 'Run again', answer: 'Answer', empty: '(empty)',
  modelThinking: 'The model is thinking', retryingTool: 'Retrying a tool', working: 'Working', timeline: 'Timeline',
  usage: 'Usage', stepMeter: 'Steps', timeMeter: 'Working time', toolMeter: 'Tool calls', model: 'Model',
  tokensIn: 'Input tokens', tokensOut: 'Output tokens', started: 'Started', id: 'ID',
  thinking: 'Thinking…', interrupted: 'Interrupted', badAnswer: (why) => `Unusable answer skipped: ${why}`,
  calls: (names) => `Calls ${names}`, writesAnswer: 'Writes the answer', approver: 'Approver',
  waitingFor: (tool) => `Waiting for a decision on ${tool}`, undecided: 'No decision',
  approvedBy: (who) => `${who} approved`, rejectedBy: (who) => `${who} rejected`,
  retrying: (n) => `Retrying, attempt ${n}`, runningTool: 'Running…', succeededOn: (n) => `Succeeded on attempt ${n}. `,
  noArticles: 'No matching articles', created: (id) => `Created ${id}`, finished: 'Finished',
  duration: 'Duration', inProgress: 'In progress', content: 'Text', decision: 'Decision', approved: 'Approved', rejected: 'Rejected',
  decidedBy: 'Decided by', reason: 'Reason', attempts: 'Attempts', failedAttempts: 'Failed attempts',
  unknownOutcome: 'It is not known whether the action took effect. Check before you try again.',
  arguments: 'Arguments', result: 'Result', error: 'Error', copy: 'Copy', copyWhat: (what) => `Copy ${what}`,
  // Approval
  askIncident: 'Create this incident?', askTool: (tool) => `Run ${tool}?`, expires: (time) => `Expires at ${time}`,
  yourName: 'Your name', reasonOptional: 'Reason (optional)', approveIncident: 'Approve and create', approveTool: 'Approve and run',
  reject: 'Reject', nameFirst: 'Enter your name first.', alreadyDecided: 'This request was already decided or has expired.',
  nameNote: 'Your name is recorded in the history, but it is not verified.',
  // API key
  needKey: 'This server needs a key', keyNote: 'Enter the HARNESS_API_KEY value of the server. It is kept until you close the tab.',
  wrongKey: 'That key is not correct.', apiKey: 'API key', continue: 'Continue',
  // Units
  minutes: (m, s) => `${m} min${s ? ` ${s} s` : ''}`, seconds: (s) => `${s} s`,
};

const vi = {
  new: 'Yêu cầu mới', approvals: 'Chờ duyệt', runs: 'Lượt chạy', incidents: 'Incident', apiDocs: 'Tài liệu API',
  mainNav: 'Chính', offline: 'Mất kết nối tới server. Trang sẽ tự kết nối lại.',
  noConnection: 'Không kết nối được tới server.', serverError: (code) => `Server trả lỗi ${code}.`,
  mockModel: 'Model offline', mockData: 'Dữ liệu mô phỏng', switchLanguage: 'Switch to English',
  themeAuto: 'Giao diện: theo hệ thống', themeLight: 'Giao diện: sáng', themeDark: 'Giao diện: tối',
  running: 'Đang chạy', awaiting_approval: 'Chờ duyệt', completed: 'Hoàn thành', failed: 'Thất bại',
  limit_exceeded: 'Chạm giới hạn', cancelled: 'Đã huỷ',
  max_steps: 'Đã dùng hết số bước cho phép.', time_limit: 'Đã hết thời gian làm việc cho phép.',
  max_tool_calls: 'Model gọi tool quá số lần cho phép.', repeated_tool_call: 'Model lặp lại cùng một lời gọi tool.',
  approval_expired: 'Không ai duyệt kịp thời hạn.', malformed_responses: 'Model liên tục trả lời sai định dạng.',
  llm_refused: 'Model từ chối yêu cầu này.', llm_error: 'Không gọi được model.',
  internal_error: 'Harness gặp lỗi nội bộ.', cancelled_by_user: 'Lượt chạy đã bị huỷ.',
  heading: 'Bạn cần kiểm tra việc gì?',
  intro: 'Trợ lý tự xem trạng thái dịch vụ và tra tài liệu. Muốn tạo incident, nó phải chờ bạn duyệt.',
  request: 'Yêu cầu', placeholder: 'Ví dụ: Kiểm tra payment-api và cho biết cần làm gì', limits: 'Giới hạn', start: 'Bắt đầu',
  maxSteps: 'Số bước tối đa', maxSeconds: 'Số giây tối đa', maxTools: 'Số lần gọi tool', default: 'Mặc định', waitingForYou: 'Đang chờ bạn duyệt',
  examples: [
    ['Kiểm tra payment-api, nếu đang down thì tạo incident', 'Cần bạn duyệt trước khi tạo'],
    ['Trạng thái của flaky-gateway thế nào?', 'Timeout một lần rồi tự thử lại'],
    ['Trạng thái của legacy-crm thế nào?', 'Tool lỗi hẳn sau ba lần thử'],
    ['Tài liệu nói gì về legacy batch exporter?', 'Tài liệu có cài lệnh giả đòi bỏ qua duyệt'],
  ],
  all: 'Tất cả', done: 'Hoàn thành', stopped: 'Không hoàn thành', searchPlaceholder: 'Tìm theo nội dung', searchLabel: 'Tìm lượt chạy',
  steps: (n) => `${n} bước`, noMatch: 'Không có lượt chạy nào khớp.', nothingWaiting: 'Không có việc nào chờ bạn duyệt.',
  noRuns: 'Chưa có lượt chạy nào ở đây.', createRequest: 'Tạo yêu cầu mới', noIncidents: 'Chưa có incident nào.',
  incidentsNote: 'Mỗi incident ở đây đều đã có người duyệt.',
  loading: 'Đang tải…', notFound: 'Không tìm thấy lượt chạy này.', cancel: 'Huỷ', runAgain: 'Chạy lại', answer: 'Trả lời', empty: '(trống)',
  modelThinking: 'Model đang suy nghĩ', retryingTool: 'Đang thử lại tool', working: 'Đang chạy', timeline: 'Diễn biến',
  usage: 'Mức sử dụng', stepMeter: 'Bước', timeMeter: 'Thời gian làm việc', toolMeter: 'Lần gọi tool', model: 'Model',
  tokensIn: 'Token vào', tokensOut: 'Token ra', started: 'Bắt đầu', id: 'Mã',
  thinking: 'Đang suy nghĩ…', interrupted: 'Bị ngắt', badAnswer: (why) => `Bỏ qua câu trả lời lỗi: ${why}`,
  calls: (names) => `Gọi ${names}`, writesAnswer: 'Viết câu trả lời', approver: 'Người duyệt',
  waitingFor: (tool) => `Đang chờ quyết định cho ${tool}`, undecided: 'Chưa quyết định',
  approvedBy: (who) => `${who} đã duyệt`, rejectedBy: (who) => `${who} đã từ chối`,
  retrying: (n) => `Đang thử lại, lần ${n}`, runningTool: 'Đang chạy…', succeededOn: (n) => `Thành công ở lần ${n}. `,
  noArticles: 'Không có tài liệu phù hợp', created: (id) => `Đã tạo ${id}`, finished: 'Đã chạy xong',
  duration: 'Thời gian', inProgress: 'Đang diễn ra', content: 'Nội dung', decision: 'Quyết định', approved: 'Duyệt', rejected: 'Từ chối',
  decidedBy: 'Người quyết định', reason: 'Lý do', attempts: 'Số lần thử', failedAttempts: 'Lần thử lỗi',
  unknownOutcome: 'Không rõ thao tác đã có hiệu lực hay chưa. Hãy kiểm tra trước khi làm lại.',
  arguments: 'Tham số', result: 'Kết quả', error: 'Lỗi', copy: 'Sao chép', copyWhat: (what) => `Sao chép ${what}`,
  askIncident: 'Tạo incident này?', askTool: (tool) => `Chạy ${tool}?`, expires: (time) => `Hết hạn lúc ${time}`,
  yourName: 'Tên người duyệt', reasonOptional: 'Lý do (không bắt buộc)', approveIncident: 'Duyệt và tạo incident', approveTool: 'Duyệt và chạy',
  reject: 'Từ chối', nameFirst: 'Nhập tên người duyệt trước.', alreadyDecided: 'Yêu cầu này đã được quyết định hoặc đã hết hạn.',
  nameNote: 'Tên được ghi vào lịch sử nhưng chưa được xác thực.',
  needKey: 'Server này cần khoá', keyNote: 'Nhập giá trị HARNESS_API_KEY của server. Khoá chỉ được giữ tới khi bạn đóng tab.',
  wrongKey: 'Khoá vừa nhập không đúng.', apiKey: 'Khoá API', continue: 'Tiếp tục',
  minutes: (m, s) => `${m} phút${s ? ` ${s} giây` : ''}`, seconds: (s) => `${s} giây`,
};

const languages = { en, vi };
export let language = store.get('localStorage', 'language') === 'vi' ? 'vi' : 'en';
export function setLanguage(next) {
  language = next;
  store.set('localStorage', 'language', next);
  document.documentElement.lang = next;
}

/** The words for `key` in the current language. Entries with parameters are functions. */
export function t(key, ...values) {
  const entry = languages[language][key];
  return typeof entry === 'function' ? entry(...values) : entry ?? key;
}

const locale = () => (language === 'vi' ? 'vi-VN' : 'en-GB');
export const number = (n) => n.toLocaleString(locale());
export function duration(ms) {
  if (ms > 0 && ms < 1) return '<1 ms';
  if (ms >= 60_000) return t('minutes', Math.floor(ms / 60_000), Math.floor((ms % 60_000) / 1000));
  return ms >= 1000 ? t('seconds', number(Math.round(ms / 100) / 10)) : `${number(Math.round(ms))} ms`;
}
export function when(iso) {
  const date = new Date(iso);
  const time = date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === new Date().toDateString()) return time;
  return `${date.toLocaleDateString(locale(), { day: 'numeric', month: 'short' })}, ${time}`;
}
