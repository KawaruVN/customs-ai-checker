'use strict';
const $ = (id) => document.getElementById(id);
let sid = '',
  dossier = null,
  version = 0;
let rowIdentifiers = new WeakMap();
const sourcePanels = new Map();
const sourceFamilies = ['invoices', 'packing_lists', 'transports', 'arrival_notices', 'supporting_documents'];
const fieldDefs = [
  ['bill_number', 'Số vận đơn'],
  ['actual_pieces', 'Số kiện thực tế'],
  ['gross_weight', 'Trọng lượng cả bì'],
  ['weight_unit', 'Đơn vị trọng lượng'],
  ['package_type', 'Loại kiện'],
  ['loading_place_name', 'Địa điểm xếp hàng — tên khai'],
  ['loading_place_code', 'Địa điểm xếp hàng — mã khai'],
  ['flight', 'Chuyến bay'],
  ['vessel', 'Tên tàu'],
  ['voyage', 'Chuyến tàu'],
  ['eta', 'Ngày đến dự kiến (YYYY-MM-DD)'],
  ['actual_arrival', 'Ngày đến thực tế (YYYY-MM-DD)'],
  ['containers', 'Container khai (phân cách ;)'],
  ['seals', 'Số seal khai (phân cách ;)'],
  ['origin_certificate_references', 'Số C/O áp dụng (phân cách ;)'],
  ['invoice_references', 'Số hóa đơn tham chiếu (phân cách ;)'],
  ['invoice_date', 'Ngày hóa đơn (SỐ=YYYY-MM-DD)'],
  ['currency', 'Tiền tệ'],
  ['delivery_term', 'Incoterms / điều kiện giao hàng'],
  ['total_value', 'Tổng trị giá'],
  ['freight', 'Cước vận chuyển'],
  ['insurance', 'Phí bảo hiểm (không phải giá trị bảo hiểm)'],
  ['importer_name', 'Tên người nhập khẩu'],
  ['importer_tax_id', 'Mã số thuế người nhập khẩu'],
  ['exporter_name', 'Tên người xuất khẩu'],
  ['exporter_tax_id', 'Mã số thuế người xuất khẩu'],
  ['declaration_type', 'Loại hình tờ khai'],
  ['customs_office', 'Mã cơ quan hải quan'],
];
const canonicalNames = new Set([
  'currency',
  'delivery_term',
  'total_value',
  'freight',
  'insurance',
  'declaration_type',
  'customs_office',
]);
function manual(v) {
  return String(v).trim() === ''
    ? null
    : { raw_value: String(v), normalized_value: String(v).trim(), origin: 'MANUAL' };
}
function value(f) {
  return f?.normalized_value ?? '';
}
function node(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
async function api(path, options = {}) {
  const r = await fetch(path, options);
  let d;
  try {
    d = await r.json();
  } catch {
    throw Error('Không đọc được phản hồi máy chủ.');
  }
  if (!r.ok) {
    if (r.status === 404 && path.includes('/report'))
      throw Error('Chưa có báo cáo. Hãy lưu và chạy kiểm tra.');
    if (Array.isArray(d.detail))
      throw Error(
        'Kiểm tra định dạng dữ liệu tại ' + d.detail.map((e) => e.loc?.slice(1).join(' › ')).join(', '),
      );
    throw Error(
      typeof d.detail === 'string' ? d.detail : (d.detail?.message ?? 'Không thực hiện được thao tác.'),
    );
  }
  return d;
}
let dirty = false;
function changed() {
  if ($('previewResult').querySelector('button'))
    $('previewResult').replaceChildren(
      node('p', 'Bản nháp đã thay đổi. Hãy đối chiếu lại trước khi nhập.', 'muted'),
    );
  dirty = true;
  updateBadge();
  queueMicrotask(checklist);
  $('report').replaceChildren(node('p', 'Bản nháp có thay đổi. Hãy lưu rồi chạy kiểm tra lại.', 'notice'));
}
$('reviewDraft').addEventListener('input', (event) => {
  if (
    event.target.type !== 'search' &&
    !event.target.closest('#excelReview') &&
    !['sourceReviewer', 'draftJson', 'importJson'].includes(event.target.id)
  )
    changed();
});
window.addEventListener('beforeunload', (event) => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = true;
  }
});
function mayDiscard() {
  return !dirty || confirm('Bỏ thay đổi chưa lưu và đọc hồ sơ?');
}
function reportPath(suffix) {
  if (dirty || !version) throw Error('Hãy lưu bản nháp trước khi kiểm tra hoặc tải báo cáo.');
  return base() + suffix + '?expected_version=' + version;
}
const icons = {
  box: 'M12 2 2 7v10l10 5 10-5V7z M2 7l10 5 10-5M12 12v10M7 4.5l10 5',
  folder: 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18',
  plus: 'M12 4v16M4 12h16',
  plane: 'M10 14 3 11l2-2 9 1 6-6q3-2 2 2l-7 7 1 8-2 1-3-7-5 4-3-1 2-2-1-3 2-1z',
  ship: 'M3 14l9-4 9 4-2 5M5 19l-2-5m3-1V6h12v7M10 6V3h4v3m-2 4v7M2 21q3-3 6 0 4-3 8 0 3-3 6 0',
  upload: 'M12 16V3m-5 5 5-5 5 5M3 15v5h18v-5',
  download: 'M12 3v13m-5-5 5 5 5-5M3 16v5h18v-5',
  layers: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  file: 'M5 2h10l5 5v15H5zM14 2v6h6m-11 5h7m-7 4h5',
  check: 'M20 11v9H4V4h11m-6 7 3 3L22 3',
  time: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9 9a3 3 0 1 1 4 3q-1 .4-1 2m0 3v.1',
  monitor: 'M2 4h20v13H2zM12 17v4m-4 0h8',
  save: 'M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-7h9v7',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  refresh: 'M21 4v6h-6M3 20v-6h6M4 9a8.5 8.5 0 0 1 17 1M3 14a8.5 8.5 0 0 0 17 1',
};
function icon(element, key) {
  const ns = 'http://www.w3.org/2000/svg',
    svg = document.createElementNS(ns, 'svg'),
    path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', icons[key]);
  svg.append(path);
  element.dataset.icon = key;
  element.append(svg);
}
document.querySelectorAll('[data-icon]').forEach((el) => icon(el, el.dataset.icon));
const short = (id) => id?.slice(-8).toUpperCase() ?? '';
const dateText = (iso) => new Date(iso).toLocaleString('vi-VN', { dateStyle: 'short', timeStyle: 'short' });
const modeName = (mode) => (mode === 'SEA' ? 'Đường biển' : 'Hàng không');
const families = {
  invoices: 'Hóa đơn',
  packing_lists: 'Phiếu đóng gói',
  transports: 'Vận đơn',
  arrival_notices: 'Thông báo hàng đến (AN)',
  supporting_documents: 'Chứng từ bổ sung',
};
let shipments = [],
  modeFilter = 'ALL',
  page = 0,
  timer,
  pending = false;
function tell(text, error = false) {
  clearTimeout(timer);
  $('busy').hidden = !text;
  $('busy').textContent = text;
  $('busy').classList.toggle('error', error);
  if (!error && !pending) timer = setTimeout(() => ($('busy').hidden = true), 4200);
}
async function action(fn, message = 'Đang xử lý…') {
  if (pending) return;
  pending = true;
  document.body.setAttribute('aria-busy', 'true');
  const controls = [...document.querySelectorAll('button,input,select,textarea')].filter(
    (el) => !el.disabled,
  );
  controls.forEach((el) => (el.disabled = true));
  tell(message);
  let result = '',
    failed = false;
  try {
    const message = await fn();
    if (typeof message === 'string') result = message;
  } catch (error) {
    failed = true;
    result = error.message;
    if ($('createBox').open) $('createError').textContent = result;
  } finally {
    pending = false;
    controls.forEach((el) => (el.disabled = false));
    document.body.removeAttribute('aria-busy');
    if (!$('home').hidden) renderRows();
    updateBadge();
    tell(result, failed);
  }
}
function updateBadge() {
  $('draftVersion').classList.toggle('unsaved', dirty);
  $('draftVersion').textContent =
    (version ? 'Bản ' + version : 'Bản mới') + (dirty ? ' · Chưa lưu' : version ? ' · Đã lưu' : '');
}
async function refresh() {
  shipments = await api('/v1/shipments?summary=true');
  $('recent').replaceChildren();
  if (shipments.length) $('recent').append(node('small', 'HỒ SƠ GẦN ĐÂY'));
  for (const s of shipments.slice(0, 5)) {
    const b = node('button', s.title);
    b.title = s.title + ' · ' + s.shipment_id;
    b.append(node('small', s.mode + ' · ' + short(s.shipment_id)));
    b.onclick = () => action(() => openShipment(s));
    $('recent').append(b);
  }
  renderRows();
}
function renderRows() {
  for (const b of document.querySelectorAll('[data-filter]')) {
    const m = b.dataset.filter;
    b.setAttribute('aria-pressed', String(m === modeFilter));
    $('count' + m).textContent = shipments.filter((s) => m === 'ALL' || s.mode === m).length;
  }
  const query = $('search').value.trim().toLocaleLowerCase('vi'),
    stage = $('stage').value;
  const list = shipments.filter(
    (s) =>
      (modeFilter === 'ALL' || s.mode === modeFilter) &&
      (s.title + ' ' + s.shipment_id).toLocaleLowerCase('vi').includes(query) &&
      (!stage || stage === (s.version ? 'draft' : s.files ? 'files' : 'empty')),
  );
  page = Math.min(page, Math.max(0, Math.ceil(list.length / 10) - 1));
  const start = page * 10;
  $('rows').replaceChildren();
  for (const s of list.slice(start, start + 10)) {
    const row = node('tr'),
      name = node('td'),
      link = node('button', s.title),
      mode = node('td');
    link.title = s.shipment_id;
    link.setAttribute('aria-label', s.title + ' · ' + short(s.shipment_id));
    name.append(link, node('small', 'SHP-' + short(s.shipment_id)));
    const badge = node('span', modeName(s.mode), 'badge ' + s.mode),
      symbol = node('span');
    icon(symbol, s.mode === 'SEA' ? 'ship' : 'plane');
    badge.prepend(symbol);
    mode.append(badge);
    row.append(
      name,
      mode,
      node('td', s.files + ' tệp'),
      node('td', s.version ? 'Bản ' + s.version : 'Chưa lưu'),
      node('td', dateText(s.created_at)),
      node('td', '→'),
    );
    row.onclick = () => action(() => openShipment(s));
    $('rows').append(row);
  }
  $('shipments').hidden = !list.length;
  $('empty').hidden = !!list.length;
  $('emptyTitle').textContent = shipments.length ? 'Không tìm thấy hồ sơ' : 'Tạo hồ sơ đầu tiên';
  $('emptyText').textContent = shipments.length
    ? 'Thử tìm theo mã lô hoặc bỏ bộ lọc.'
    : 'Bắt đầu với tên lô hàng và phương thức vận chuyển.';
  $('emptyAction').textContent = shipments.length ? 'Xóa bộ lọc' : 'Tạo hồ sơ';
  $('range').textContent =
    (list.length ? start + 1 + '–' + Math.min(start + 10, list.length) + ' / ' : '') +
    list.length +
    ' hồ sơ' +
    (shipments.length === 1000 ? ' · Trong 1.000 hồ sơ mới nhất' : '');
  $('previous').disabled = !page;
  $('next').disabled = start + 10 >= list.length;
}
function filterRows() {
  page = 0;
  renderRows();
}
$('search').oninput = $('stage').onchange = filterRows;
document.querySelectorAll('[data-filter]').forEach(
  (button) =>
    (button.onclick = () => {
      modeFilter = button.dataset.filter;
      filterRows();
    }),
);
$('previous').onclick = () => {
  page--;
  renderRows();
};
$('next').onclick = () => {
  page++;
  renderRows();
};
$('refresh').onclick = () => action(refresh);
function newShipment() {
  $('newForm').reset();
  $('createError').textContent = '';
  $('createBox').showModal();
}
$('new').onclick = $('newSide').onclick = newShipment;
$('emptyAction').onclick = () => {
  if (!shipments.length) {
    newShipment();
    return;
  }
  $('stage').value = $('search').value = '';
  modeFilter = 'ALL';
  filterRows();
};
$('cancel').onclick = () => $('createBox').close();
$('guide').onclick = () => $('help').showModal();
const slotDefs = {
  invoice: ['INV', 'Invoice', 'Hóa đơn thương mại'],
  packing: ['PL', 'Packing List', 'Phiếu đóng gói'],
  bill: ['B/L', 'Vận đơn', 'B/L hoặc AWB'],
  arrival: ['AN', 'Arrival Notice', 'Thông báo hàng đến'],
  co: ['C/O', 'Xuất xứ', 'C/O và bản scan Form E'],
  declaration: ['TK', 'Tờ khai ECUS', 'Bảng kê và bản in Excel'],
};
const pickedFiles = new Map();

function resetPreview() {
  $('quickResult').hidden = true;
  $('quickResult').replaceChildren();
  const all = [...pickedFiles.values()].flat();
  $('picked').textContent = all.length
    ? all.length + ' tệp · ' + (all.reduce((n, f) => n + f.size, 0) / 1048576).toFixed(2) + ' MB'
    : 'PDF, Word (.docx), XLS, XLSX · Tối đa 20 tệp';
  $('runQuick').disabled = $('clearQuick').disabled = !all.length;
}

for (const [role, [code, name, hint]] of Object.entries(slotDefs)) {
  const group = node('div', undefined, 'slot');
  const button = node('button', undefined, 'secondary');
  const input = node('input');
  const list = node('div');
  const label = node('span');
  const marker = node('span');
  icon(marker, 'upload');
  label.append(node('strong', name), node('small', hint));
  button.append(node('b', code), label, marker);
  button.type = 'button';
  button.setAttribute('aria-label', 'Thêm ' + name);
  input.type = 'file';
  input.hidden = input.multiple = true;
  input.accept = role === 'declaration' ? '.xls,.xlsx' : '.pdf,.docx,.xls,.xlsx';
  input.id = 'slot-' + role;
  const files = [];
  pickedFiles.set(role, files);
  function draw() {
    list.replaceChildren();
    group.classList.toggle('filled', !!files.length);
    files.forEach((file, index) => {
      const line = node('div');
      const remove = node('button', '×', 'secondary');
      remove.setAttribute('aria-label', 'Bỏ ' + file.name);
      remove.onclick = () => {
        files.splice(index, 1);
        draw();
        button.focus();
      };
      line.append(node('span', file.name), remove);
      list.append(line);
    });
    resetPreview();
  }
  function add(selection) {
    if (pending || !selection.length) return;
    if ([...selection].some(file => file.name.toLowerCase().endsWith('.doc')))
      return tell('Với Word đời cũ (.doc), hãy lưu thành .docx rồi chọn lại.', true);
    if ([...pickedFiles.values()].flat().length + selection.length > 20)
      return tell('Mỗi lượt kiểm nhanh nhận tối đa 20 tệp.', true);
    const extensions = input.accept.split(',');
    if ([...selection].some(file => !extensions.some(ext => file.name.toLowerCase().endsWith(ext))))
      return tell('Ô ' + name + ' nhận ' + extensions.join(', ') + '. Vui lòng chọn lại.', true);
    files.push(...selection);
    draw();
    tell('');
  }
  button.onclick = () => input.click();
  input.onchange = () => {
    add(input.files);
    input.value = '';
  };
  button.ondragover = (e) => {
    e.preventDefault();
    if (!pending) group.classList.add('over');
  };
  button.ondragleave = () => group.classList.remove('over');
  button.ondrop = (e) => {
    e.preventDefault();
    group.classList.remove('over');
    add(e.dataTransfer.files);
  };
  group.append(button, input, list);
  $('slots').append(group);
}

function clearQuick() {
  for (const files of pickedFiles.values()) files.length = 0;
  document.querySelectorAll('.slot').forEach(group => {
    group.classList.remove('filled');
    group.lastElementChild.replaceChildren();
  });
  resetPreview();
}
$('clearQuick').onclick = () => {
  clearQuick();
  tell('');
};
resetPreview();

function runQuick(ocr) {
  return action(async () => {
    const panel = $('quickResult');
    panel.replaceChildren();
    panel.hidden = true;
    const data = new FormData();
    for (const [role, files] of pickedFiles) for (const file of files) data.append(role, file);
    const result = await api('/quick-check' + (ocr ? '?ocr=true' : ''), {method: 'POST', body: data});
    const reviews = result.files.filter(f => f.review);
    const labels = ['Kết quả sơ bộ'];
    if (reviews.length) labels.push(reviews.length + ' tệp cần xác minh');
    if (result.notes.length) labels.push(result.notes.length + ' lưu ý');
    panel.append(node('h2', labels.join(' · ')),
      node('p', 'Chỉ so các tệp đã chọn. Chưa xác nhận cùng lô, phiên bản hoặc điều kiện khai báo.'));
    if (result.missing.length) panel.append(node('p', 'Chưa có trong lượt này · ' + result.missing.join(', ')));
    for (const note of result.notes) panel.append(node('p', note, 'quickWarning'));
    for (const row of reviews) {
      const title = slotDefs[row.slot][1] + ' · ' + row.name;
      if (row.fields?.length && !row.incomplete) {
        const card = node('div', undefined, 'readCard');
        card.append(node('strong', title), node('span', row.heading));
        const values = node('div', undefined, 'readValues');
        for (const field of row.fields) {
          const cell = node('div');
          cell.append(node('small', field.label), node('strong', field.raw), node('small', field.source));
          values.append(cell);
        }
        card.append(values);
        panel.append(card);
      } else {
        panel.append(node('p', title + ' — ' + row.summary, 'quickWarning'));
      }
      if (row.excerpts?.length) {
        const text = node('details', undefined, 'quickText');
        text.append(node('summary', 'Xem chữ đọc được · ' + row.name));
        for (const part of row.excerpts) {
          text.append(node('strong', part.source), node('pre', part.text));
        }
        panel.append(text);
      }
    }
    if (reviews.some(row => row.scan)) {
      const scan = node('button', 'Đọc thêm C/O scan trên máy');
      scan.onclick = () => runQuick(true);
      panel.append(scan);
    }
    if (!result.checks.length && !reviews.length)
      panel.append(node('p', 'Chưa có phép đối chiếu hoàn tất. Xem kết quả đọc từng tệp.'));
    for (const line of result.checks) panel.append(node('p', line, 'quickLine'));
    const detail = node('details');
    detail.open = !result.checks.length && reviews.length < result.files.length;
    detail.append(node('summary', 'Chi tiết ' + result.files.length + ' tệp'));
    for (const row of result.files)
      detail.append(node('p', slotDefs[row.slot][1] + ' · ' + row.name + ' — ' + row.summary));
    panel.append(detail);
    panel.hidden = false;
    panel.focus({preventScroll:true});
    panel.scrollIntoView({block:'start'});
  }, ocr ? 'Đang đọc thêm ảnh C/O trên máy…' : 'Đang đọc và đối chiếu. PDF scan sẽ được nhận dạng trên máy, có thể mất thêm thời gian…');
}
$('runQuick').onclick = () => runQuick(false);

function shell(open) {
  if (open) clearQuick();
  $('workspace').hidden =
    $('flow').hidden =
    $('save').hidden =
    $('reload').hidden =
    $('draftVersion').hidden =
      !open;
  $('home').hidden = $('recent').hidden = open;
  $('homeLink').setAttribute('aria-current', open ? 'false' : 'page');
  if (!open) {
    $('trail').textContent = '';
    $('draftVersion').textContent = '';
    document.title = 'Customs AI Checker · Hồ sơ lô hàng';
  }
  window.scrollTo(0, 0);
}
document.querySelectorAll('[data-home]').forEach(
  (el) =>
    (el.onclick = () =>
      action(async () => {
        if (!mayDiscard()) return;
        sid = '';
        version = 0;
        dossier = null;
        dirty = false;
        $('sourceReviewer').value = '';
        shell(false);
        await refresh();
      })),
);
function showPanel(id, target) {
  if (id === 'results' && !$('report').childNodes.length)
    $('report').append(
      node(
        'p',
        version
          ? 'Mở báo cáo gần nhất hoặc chạy kiểm tra trên bản đã lưu.'
          : 'Lưu bản nháp để bắt đầu kiểm tra.',
        'notice',
      ),
    );

  document.querySelectorAll('.panel').forEach((p) => (p.hidden = p.id !== id));
  document
    .querySelectorAll('[data-panel]')
    .forEach((b) => b.setAttribute('aria-current', id === b.dataset.panel ? 'page' : 'false'));
  $('auth').hidden = !['sources', 'declaration'].includes(id);
  const current = $('steps').querySelector('[aria-current=page]');
  if (current) $('steps').scrollLeft = current.offsetLeft - 8;
  window.scrollTo(0, 0);
  if (target) {
    target.scrollIntoView({ block: 'center' });
    target.focus({ preventScroll: true });
  }
  if (id === 'timeline') return historyView();
}
for (const [index, b] of document.querySelectorAll('#flow button').entries()) {
  const tab = node('button', index + 1 + '. ' + b.textContent.trim());
  tab.dataset.panel = b.dataset.panel;
  $('steps').append(tab);
}
document
  .querySelectorAll('[data-panel]')
  .forEach((b) => (b.onclick = () => action(() => showPanel(b.dataset.panel))));
async function openShipment(s) {
  const previous = sid;
  sid = s.shipment_id;
  try {
    await load();
  } catch (e) {
    sid = previous;
    shell(false);
    throw e;
  }
  const identity = s.mode + ' · ' + short(sid);
  $('trail').textContent = '/ ' + s.title + ' · ' + identity;
  $('shipmentLabel').textContent = s.title;
  $('identity').textContent =
    modeName(s.mode) + ' · ' + s.shipment_id + ' · Tạo lúc ' + dateText(s.created_at);
  document.title = s.title + ' · ' + identity + ' | Customs AI Checker';
  shell(true);
  showPanel('uploads');
}
$('newForm').onsubmit = (event) => {
  event.preventDefault();
  if (!mayDiscard()) return;
  action(async () => {
    const title = $('title').value.trim();
    if (!title) throw Error('Hãy nhập tên hồ sơ.');
    const s = await api('/v1/shipments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, mode: $('mode').value }),
    });
    $('createBox').close();
    $('search').value = $('stage').value = '';
    modeFilter = 'ALL';
    page = 0;
    await refresh();
    await openShipment(s);
  });
};
async function historyView() {
  const h = await api(base() + '/history');
  const names = {
    SHIPMENT_CREATED: 'Tạo hồ sơ',
    DRAFT_CREATED: 'Lưu bản nháp',
    CO_SCAN_READ: 'Đọc C/O scan',
    CHECKS_EXECUTED: 'Kiểm tra hồ sơ',
    EXCEPTION_ACCEPTED: 'Duyệt ngoại lệ',
    DRAFT_UPDATED: 'Cập nhật tờ khai',
  };
  const table = node('table'),
    head = node('tr');
  for (const title of ['Thời gian', 'Thao tác', 'Người thực hiện', 'Tham chiếu'])
    head.append(node('th', title));
  table.append(head);
  for (const event of [...h.events].reverse()) {
    const row = node('tr');
    for (const value of [
      dateText(event.created_at),
      names[event.action] ?? event.action,
      event.actor,
      event.reference,
    ])
      row.append(node('td', value));
    table.append(row);
  }
  const scroll = node('div', undefined, 'scroll'),
    detail = node('details');
  scroll.append(table);
  detail.append(
    node('summary', 'Chi tiết phiên bản và mã xác minh'),
    node('pre', JSON.stringify(h, null, 2)),
  );
  $('audit').hidden = false;
  $('audit').replaceChildren(scroll, detail);
}
$('history').onclick = () => action(historyView);
function checklist() {
  if (!dossier) return;
  $('fileCount').textContent = sourcePanels.size;
  const list = $('checklist');
  list.replaceChildren();
  for (const family of sourceFamilies.slice(0, 4)) {
    const records = dossier[family] ?? [];
    const label =
      family === 'transports'
        ? dossier.mode === 'SEA'
          ? 'Vận đơn biển (B/L)'
          : 'Vận đơn hàng không (AWB)'
        : families[family];
    const button = node('button', label, 'secondary');
    const unresolved =
      (records.length > 1 && ['arrival_notices', 'transports'].includes(family)) ||
      records.some(
        ({ meta: m }) =>
          m.requires_review ||
          !m.active_confirmed ||
          !m.active_evidence ||
          m.hierarchy === 'UNKNOWN' ||
          m.shipment_scope !== dossier.scope ||
          !m.extraction_id ||
          !m.source_hash,
      );
    const text = !records.length
      ? 'Thiếu nguồn'
      : records.length > 1 && ['arrival_notices', 'transports'].includes(family)
        ? 'Kiểm tra bản trùng'
        : unresolved
          ? 'Cần xác minh'
          : 'Đã ghi nhận nguồn';
    button.append(
      node(
        'small',
        text + ' · ' + records.length,
        !records.length || unresolved ? 'badge NOT_CHECKED' : 'badge',
      ),
    );
    button.onclick = () =>
      showPanel('sources', $('sourceReview').querySelector('[data-family="' + family + '"]'));
    list.append(button);
  }
  if (!dossier.arrival_notices?.length)
    list.append(
      node('p', 'Thiếu thông báo hàng đến (AN). Hồ sơ bị chặn cho đến khi có nguồn phù hợp.', 'notice'),
    );
}
function queue() {
  $('queue').replaceChildren(
    ...[...$('files').files].map((f) => node('div', f.name + ' · ' + Math.ceil(f.size / 1024) + ' KB')),
  );
}
$('files').onchange = queue;
function reprocessWarning() {
  return confirm(
    'Đọc lại có thể thay thế bản trích xuất, làm mất phần sửa nguồn chưa lưu và yêu cầu xác minh lại. Bạn muốn tiếp tục?',
  );
}
function draftHeaders() {
  const headers = { 'Content-Type': 'application/json' };
  const secret = $('sourceReviewer').value;
  $('sourceReviewer').value = '';
  if (secret) headers.Authorization = 'Bearer ' + secret;
  return headers;
}
function base() {
  if (!sid) throw Error('Hãy chọn hồ sơ.');
  return '/v1/shipments/' + encodeURIComponent(sid);
}
function showCoScan(panel, scan) {
  panel.replaceChildren();
  if (!scan) return;
  panel.append(
    node(
      'p',
      scan.status === 'EXTRACTED' ? 'Đã đối chiếu C/O qua hai bộ OCR.' : 'C/O scan cần xem lại.',
      scan.status === 'EXTRACTED' ? 'status' : 'notice',
    ),
  );
  const reference = scan.evidence?.references?.[0];
  if (reference)
    panel.append(node('p', 'Số C/O: ' + reference.normalized_value + ' · Trang ' + reference.page));
  if (scan.issue_date)
    panel.append(
      node('p', 'Ngày cấp: ' + scan.issue_date.normalized_value + ' · Trang ' + scan.issue_date.page),
    );
  if (scan.overleaf_pages.length)
    panel.append(node('p', 'Trang hướng dẫn đã tách riêng: ' + scan.overleaf_pages.join(', '), 'muted'));
  if (scan.issues.includes('CO_REFERENCE_CONFLICT'))
    panel.append(
      node(
        'p',
        'Hai bộ OCR hoặc các trang đọc khác số C/O. Hãy đối chiếu các giá trị bên dưới với bản scan.',
        'notice',
      ),
    );
  if (scan.issues.includes('CO_REFERENCE_UNVERIFIED'))
    panel.append(node('p', 'Chưa đối chiếu được số C/O trên tất cả trang chứng nhận.', 'muted'));
  if (scan.issues.includes('CO_ISSUE_DATE_UNVERIFIED') || scan.issues.includes('CO_ISSUE_DATE_CONFLICT'))
    panel.append(node('p', 'Ngày cấp cần đối chiếu với bản scan.', 'muted'));
  if (scan.issues.includes('FORM_E_NOT_ESTABLISHED'))
    panel.append(node('p', 'Chưa nhận diện được tiêu đề C/O Form E.', 'muted'));
  if (scan.issues.includes('CO_LOCAL_OCR_ENGINE_UNAVAILABLE'))
    panel.append(node('p', 'Thiếu bộ OCR cục bộ để đối chiếu kết quả.', 'muted'));
  if (scan.observations.length) {
    const details = node('details');
    details.append(node('summary', 'Giá trị đọc được theo bộ OCR và trang'));
    for (const item of scan.observations) {
      const label = item.field === 'reference' ? 'Số C/O' : 'Ngày cấp';
      const method =
        item.reading === 'reference_region'
          ? ' · Vùng số C/O'
          : item.reading === 'certification_region'
            ? ' · Vùng ngày cấp'
            : ' · Toàn trang';
      details.append(
        node(
          'p',
          label + ' · Trang ' + item.page + ' · ' + item.provider + method + ': ' + item.raw_value,
          'muted',
        ),
      );
    }
    panel.append(details);
  }
}
const columns = {
  line_reference: 'Dòng',
  description: 'Tên hàng',
  hs_code: 'Mã HS',
  origin: 'Xuất xứ',
  quantity: 'Lượng',
  unit: 'Đơn vị',
  item_value: 'Trị giá',
  currency: 'Tiền tệ',
};
$('preview').onclick = () =>
  action(async () => {
    const box = $('previewResult');
    box.replaceChildren();
    const ids = [...$('declarationFiles').querySelectorAll('input:checked')].map((el) => el.value);
    if (!ids.length || ids.length > 2) throw Error('Chọn một hoặc hai tệp Excel của cùng tờ khai.');
    const data = await api(base() + '/declaration-preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document_ids: ids }),
    });
    box.append(node('h3', data.items.length + ' dòng hàng · ' + data.conflicts.length + ' xung đột'));
    for (const entry of data.warnings)
      box.append(
        node(
          'p',
          'Dòng ' +
            entry.line +
            ' · ' +
            columns[entry.field] +
            ': dấu phân cách chưa rõ trên bản in. Hãy đối chiếu ô số của bảng kê trước khi xác nhận.',
          'notice',
        ),
      );
    for (const entry of data.conflicts)
      box.append(
        node(
          'p',
          'Cần làm rõ ' +
            columns[entry.field] +
            (entry.line ? ' ở dòng ' + entry.line : ' giữa các dòng') +
            '. Chưa thể nhập.',
          'notice',
        ),
      );
    const table = node('table'),
      head = node('tr');
    for (const name of Object.values(columns)) head.append(node('th', name));
    table.append(head);
    for (const item of data.items) {
      const tr = node('tr');
      for (const key of Object.keys(columns)) {
        const field = item[key],
          td = node('td', field.value ?? 'Chưa rõ');
        for (const source of field.sources) {
          const name = source.layout === 'GOODS_LIST' ? 'Bảng kê' : 'Bản in';
          const raw = node(
            'div',
            name + ' · ' + source.sheet + '!' + source.cell + ' · ' + source.raw,
            'muted',
          );
          raw.title = sourcePanels.get(data.documents[source.layout]).filename;
          td.append(raw);
        }
        tr.append(td);
      }
      table.append(tr);
    }
    const scroll = node('div', undefined, 'scroll');
    scroll.append(table);
    box.append(scroll);
    if (data.conflicts.length) return;
    const useReferences = node('input');
    useReferences.type = 'checkbox';
    if (dossier.invoices?.length === 1) {
      const label = node(
        'label',
        'Tôi đã đối chiếu và xác nhận từng STT trên bảng này đúng bằng số dòng gốc trên hóa đơn.',
        'checklabel',
      );
      label.prepend(useReferences);
      box.append(label);
    }
    box.append(
      node(
        'p',
        'Nếu chưa xác nhận liên kết, số dòng hóa đơn sẽ để trống. Hãy nhập theo chứng từ trước khi kiểm tra.',
        'muted',
      ),
    );
    const apply = node('button', 'Tôi xác nhận đúng lô và các giá trị trên. Điền vào bản nháp');
    apply.onclick = () =>
      action(() => {
        const can = assemble(false).declaration.canonical;
        if (can.items?.length) throw Error('Bản nháp đã có dòng hàng. Không ghi đè dữ liệu.');
        const currency = data.items[0].currency.value;
        if (can.currency && value(can.currency) !== currency) throw Error('Tiền tệ khác bản nháp.');
        can.currency ??= manual(currency);
        can.items = data.items.map((row) =>
          Object.fromEntries(
            Object.keys(columns)
              .filter(
                (key) =>
                  key !== 'currency' &&
                  (key !== 'line_reference' || (useReferences.checked && dossier.invoices?.length === 1)),
              )
              .map((key) => [key, manual(row[key].value)]),
          ),
        );
        changed();
        renderDraft();
        box.replaceChildren(
          node(
            'p',
            'Đã điền ' +
              can.items.length +
              ' dòng. Quay lại bước 2 để ghi căn cứ sử dụng tệp tờ khai rồi lưu bản nháp.',
            'notice',
          ),
        );
      });
    box.append(apply);
  });
async function docs() {
  const endpoint = base();
  const all = await api(endpoint + '/documents');
  sourcePanels.clear();
  $('previewResult').replaceChildren();
  const choices = $('declarationFiles');
  choices.replaceChildren();
  for (const source of all.filter((doc) => ['xls', 'xlsx'].includes(doc.file_type))) {
    const label = node('label', source.original_filename, 'checklabel'),
      input = node('input');
    input.type = 'checkbox';
    input.value = source.document_id;
    input.onchange = () => $('previewResult').replaceChildren();
    label.prepend(input);
    choices.append(label);
  }
  if (!choices.children.length) choices.append(node('p', 'Hãy tải tệp .xls hoặc .xlsx ở bước 1.'));
  $('documents').replaceChildren(
    ...all.map((source) => {
      const details = node('details');
      const summary = node('summary', source.original_filename + ' · ' + short(source.document_id));
      const status = source.extraction_status ?? source.processing_status;
      summary.append(
        node(
          'small',
          ' · ' +
            (source.detected_document_type ?? 'Chưa phân loại') +
            ' · ' +
            (translations[status] ?? status) +
            ' · ' +
            dateText(source.upload_time),
          'muted',
        ),
      );
      const evidence = node('pre', '', 'fieldlist');
      const coPanel = node('div');
      const path = endpoint + '/documents/' + encodeURIComponent(source.document_id);
      details.append(summary);
      if (
        source.file_type === 'pdf' &&
        [null, 'UNKNOWN', 'OTHER', 'CERTIFICATE_OF_ORIGIN'].includes(source.detected_document_type ?? null)
      ) {
        const scanButton = node('button', 'Đọc C/O scan', 'secondary');
        scanButton.onclick = () =>
          action(async () => {
            if (
              (dirty ||
                coPanel.childNodes.length ||
                dossier.supporting_documents?.some((item) => item.meta.document_id === source.document_id)) &&
              !reprocessWarning()
            )
              return;
            const current = assemble(false);
            changed();
            tell('Đang đọc C/O bằng hai bộ OCR trên máy. Vui lòng giữ trang này mở.');
            const scan = await api(path + '/co-scan', { method: 'POST' });
            current.supporting_documents = (current.supporting_documents ?? []).filter(
              (record) => record.meta.document_id !== source.document_id,
            );
            if (scan.evidence && !Object.hasOwn(current.excluded_documents ?? {}, source.document_id))
              current.supporting_documents.push(scan.evidence);
            dossier = current;
            renderDraft();
            showCoScan(coPanel, scan);
            evidence.textContent = '';
            $('report').replaceChildren(
              node('p', 'Có kết quả đọc C/O mới. Xem lại nguồn trước khi lưu và chạy kiểm tra.', 'notice'),
            );
          });
        details.append(scanButton);
      }
      details.append(coPanel, evidence);
      sourcePanels.set(source.document_id, { details, filename: source.original_filename, source });
      details.ontoggle = async () => {
        if (!details.open || evidence.textContent) return;
        try {
          const { co_scan, ...other } = await api(path + '/evidence');
          showCoScan(coPanel, co_scan);
          evidence.textContent = JSON.stringify(other, null, 2);
        } catch (e) {
          evidence.textContent = e.message;
        }
      };
      return details;
    }),
  );
  if (!all.length) $('documents').append(node('p', 'Chưa có tệp trong hồ sơ.'));
  checklist();
  queue();
}
async function load() {
  const d = await api(base() + '/draft');
  version = d.version;
  dossier = d.dossier;
  dirty = false;
  for (const id of ['files', 'sourceReviewer', 'draftJson', 'importJson']) $(id).value = '';
  $('audit').textContent = '';
  $('processResult').textContent = '';
  $('actor').value = dossier.declaration?.actor ?? '';
  $('report').replaceChildren();
  $('audit').hidden = true;
  $('processResult').hidden = true;
  await docs();
  renderDraft();
}
function renderDraft() {
  if (!dossier) return;
  updateBadge();
  $('relation').value = dossier.relation_evidence ?? '';
  $('catalogVersion').value = dossier.location_catalog_version ?? '';
  $('catalog').replaceChildren();
  catalogEditor($('catalog'), 'location_catalog', 'Địa điểm xếp hàng', 'Tên trên AN', 'Mã khai');
  $('valuationEvidence').value = dossier.valuation_evidence ?? '';
  const dec = dossier.declaration ?? {};
  const can = dec.canonical ?? {};
  $('actor').value = dec.actor ?? $('actor').value;
  $('valueBasis').value = dec.value_basis ?? 'UNKNOWN';
  for (const [key] of fieldDefs) {
    let v = canonicalNames.has(key) ? value(can[key]) : value(dec[key]);
    if (['containers', 'seals', 'origin_certificate_references'].includes(key))
      v = (dec[key] ?? []).map(value).join('; ');
    if (key === 'invoice_references') v = (can.invoice_references ?? []).map(value).join('; ');
    if (key === 'invoice_date')
      v = Object.entries(dec.invoice_dates ?? {})
        .map(([ref, date]) => ref + '=' + value(date))
        .join('; ');
    if (key === 'importer_name') v = value(can.importer?.name);
    if (key === 'importer_tax_id') v = value(can.importer?.tax_id);
    if (key === 'exporter_name') v = value(can.exporter?.name);
    if (key === 'exporter_tax_id') v = value(can.exporter?.tax_id);
    $('decl_' + key).value = v;
  }
  $('sourceReview').replaceChildren();
  for (const family of sourceFamilies)
    for (const [i, record] of (dossier[family] ?? []).entries()) {
      const card = node('div', undefined, 'doc');
      card.dataset.family = family;
      const meta = record.meta;
      const source = sourcePanels.get(meta.document_id);
      card.tabIndex = -1;
      card.append(
        node('h3', families[family] + ' · ' + (source?.filename ?? meta.document_id)),
        node(
          'p',
          'Tệp ' +
            short(meta.document_id) +
            ' · Bản trích xuất ' +
            (short(meta.extraction_id) || 'chưa xác định') +
            (source ? ' · Tải lên ' + dateText(source.source.upload_time) : ''),
          'muted',
        ),
      );
      const facts = record.invoice ?? record.packing_list ?? record.transport_document ?? record;
      const factsBox = node('div', undefined, 'grid');
      for (const [key, label] of [
        ['invoice_number', 'Số hóa đơn'],
        ['document_number', 'Số vận đơn'],
        ['bill_number', 'Số vận đơn'],
        ['actual_pieces', 'Số kiện thực tế'],
        ['gross_weight', 'Trọng lượng cả bì'],
        ['package_count', 'Số kiện'],
        ['total_amount', 'Tổng tiền'],
        ['currency', 'Tiền tệ'],
        ['actual_arrival', 'Ngày đến thực tế'],
      ]) {
        const f = facts[key];
        if (!f) continue;
        const part = node('div');
        part.append(
          node('small', label, 'muted'),
          node('h3', value(f) ?? '—'),
          node(
            'small',
            [f.origin, f.page ? 'Trang ' + f.page : f.sheet, f.cell].filter(Boolean).join(' · '),
            'muted',
          ),
        );
        factsBox.append(part);
      }
      if (factsBox.children.length) card.append(factsBox);
      const preview = JSON.stringify(record, null, 2);
      const details = node('details');
      details.append(
        node('summary', 'Xem dữ liệu gốc và vị trí trích xuất'),
        node('pre', preview, 'fieldlist'),
      );
      card.append(details);
      const grid = node('div', undefined, 'grid');
      const select = document.createElement('select');
      for (const h of ['UNKNOWN', 'DIRECT', 'MASTER', 'HOUSE']) select.add(new Option(h, h));
      select.value = record.meta.hierarchy;
      select.onchange = () => (record.meta.hierarchy = select.value);
      const label = node('label', 'Cấp chứng từ');
      label.append(select);
      grid.append(label);
      const scope = document.createElement('input');
      scope.value = record.meta.shipment_scope ?? dossier.scope;
      scope.oninput = () => (record.meta.shipment_scope = scope.value);
      const sl = node('label', 'Phạm vi lô được xác nhận');
      sl.append(scope);
      grid.append(sl);
      const evidence = document.createElement('input');
      evidence.value = record.meta.active_evidence ?? '';
      evidence.placeholder = 'Căn cứ chọn bản có hiệu lực';
      evidence.oninput = () => (record.meta.active_evidence = evidence.value || null);
      const el = node('label', 'Căn cứ xác minh');
      el.append(evidence);
      grid.append(el);
      const active = document.createElement('input');
      active.type = 'checkbox';
      active.checked = record.meta.active_confirmed;
      active.onchange = () => (record.meta.active_confirmed = active.checked);
      const al = node('label', 'Tôi đã xác minh đúng lô và bản có hiệu lực', 'checklabel');
      al.prepend(active);
      grid.append(al);
      card.append(grid);
      if (record.meta.requires_review)
        card.append(node('p', 'Dữ liệu trích xuất cần kiểm tra lại với bản gốc.', 'notice'));
      if (family !== 'supporting_documents') addSourceInputs(card, record, family);
      renderExclusionControl(card, record, family);
      $('sourceReview').append(card);
    }
  renderDeclItems();
  renderContext();
  renderExceptionRequests();
  showMode();
  checklist();
  renderExclusions().catch((error) => {
    $('excludedReview').textContent = error.message;
  });
}
function renderExclusionControl(card, record, family) {
  const detail = node('details');
  detail.append(node('summary', 'Loại bản này khỏi hồ sơ'));
  const label = node('label', 'Lý do và căn cứ chọn bản khác');
  const input = document.createElement('input');
  label.append(input);
  const exclude = node('button', 'Ghi nhận loại bản này', 'secondary');
  exclude.onclick = () =>
    action(() => {
      const reason = input.value.trim();
      if (!reason) throw Error('Ghi lý do loại bản này.');
      assemble(false);
      dossier.excluded_documents ??= {};
      dossier.excluded_documents[record.meta.document_id] = reason;
      dossier[family] = dossier[family].filter((item) => item.meta.document_id !== record.meta.document_id);
      changed();
      renderDraft();
    });
  detail.append(label, exclude);
  card.append(detail);
}
function editField(container, label, current, setter, docid) {
  const l = node('label', label);
  const input = document.createElement('input');
  input.value = value(current);
  input.oninput = () => {
    const f = manual(input.value);
    if (f && docid) f.source_document_id = docid;
    setter(f);
  };
  l.append(input);
  container.append(l);
}
const itemNames = {
  ...columns,
  line_reference: 'Dòng hóa đơn',
  item_number: 'STT gốc',
  item_code: 'Mã hàng',
  unit_price: 'Đơn giá',
  amount: 'Thành tiền',
  package_number: 'Số kiện',
  gross_weight: 'Cả bì',
  net_weight: 'Tịnh',
};
function itemEditor(container, items, keys, docid, extend) {
  container.classList.add('items');
  const bar = node('div', undefined, 'toolbar'),
    search = node('input'),
    count = node('strong'),
    add = node('button', '+ Thêm dòng', 'secondary');
  search.type = 'search';
  search.placeholder = 'Tìm STT, mã, model, mô tả, HS…';
  search.setAttribute('aria-label', search.placeholder);
  const label = node('label', undefined, 'search');
  label.append(search);
  bar.append(count, label, add);
  const table = node('table'),
    scroll = node('div', undefined, 'scroll'),
    head = node('thead'),
    row = node('tr'),
    body = node('tbody');
  for (const name of [
    'STT',
    ...keys.map((k) => itemNames[k] ?? k),
    ...(extend ? ['Mã hàng, model, giấy phép'] : []),
    '',
  ])
    row.append(node('th', name));
  head.append(row);
  table.append(head, body);
  scroll.append(table);
  container.replaceChildren(bar, scroll);
  function filter() {
    const text = search.value.trim().toLocaleLowerCase('vi');
    let total = 0;
    for (const tr of body.rows) {
      tr.hidden =
        !!text &&
        ![tr.cells[0].textContent, ...Array.from(tr.querySelectorAll('input'), (el) => el.value)].some((v) =>
          v.toLocaleLowerCase('vi').includes(text),
        );
      if (!tr.hidden) total++;
    }
    count.textContent = total + ' / ' + items.length + ' dòng';
  }
  function draw() {
    body.replaceChildren();
    items.forEach((item, index) => {
      const tr = node('tr');
      tr.append(node('td', index + 1));
      for (const key of keys) {
        const td = node('td'),
          input = node('input');
        input.setAttribute('aria-label', (itemNames[key] ?? key) + ' · dòng ' + (index + 1));
        input.value = value(item[key]);
        input.dataset.field = key;
        input.oninput = () => {
          const f = manual(input.value);
          if (f && docid) f.source_document_id = docid;
          item[key] = f;
        };
        td.append(input);
        tr.append(td);
      }
      if (extend) {
        const extra = node('td'),
          detail = node('details');
        detail.append(node('summary', 'Chi tiết'));
        extend(detail, item);
        extra.append(detail);
        tr.append(extra);
      }
      const td = node('td'),
        remove = node('button', 'Bỏ dòng', 'secondary');
      remove.onclick = () => {
        if (!confirm('Bỏ dòng ' + (index + 1) + ' khỏi bản nháp?')) return;
        changed();
        items.splice(index, 1);
        draw();
      };
      td.append(remove);
      tr.append(td);
      body.append(tr);
    });
    filter();
  }
  add.onclick = () => {
    changed();
    search.value = '';
    items.push(Object.fromEntries(keys.map((k) => [k, null])));
    draw();
    body.lastChild.querySelector('input').focus();
  };
  search.oninput = filter;
  draw();
}
function addSourceInputs(card, record, family) {
  const detail = node('details');
  detail.append(node('summary', 'Xem và đề nghị sửa dữ liệu nguồn'));
  const grid = node('div', undefined, 'grid');
  const doc = record.invoice ?? record.packing_list ?? record.transport_document ?? record;
  for (const key of Object.keys(doc)) {
    if (
      [
        'meta',
        'mode',
        'items',
        'container_numbers',
        'seal_numbers',
        'containers',
        'seals',
        'invoice_references',
      ].includes(key)
    )
      continue;
    if (['seller', 'buyer', 'ship_to', 'shipper', 'consignee', 'notify_party'].includes(key)) {
      for (const part of ['name', 'tax_id', 'address'])
        editField(
          grid,
          key + '.' + part,
          doc[key]?.[part],
          (v) => {
            doc[key] ??= {};
            doc[key][part] = v;
          },
          record.meta.document_id,
        );
    } else if (doc[key] === null || typeof doc[key]?.origin === 'string')
      editField(grid, key, doc[key], (v) => (doc[key] = v), record.meta.document_id);
  }
  for (const key of ['container_numbers', 'seal_numbers', 'containers', 'seals', 'invoice_references']) {
    if (Array.isArray(doc[key])) {
      const label = node('label', key + ' (ngăn cách bằng ;)');
      const input = document.createElement('input');
      input.value = doc[key].map(value).join('; ');
      input.oninput = () => {
        doc[key] = input.value
          .split(';')
          .filter((v) => v.trim())
          .map((v) => ({ ...manual(v), source_document_id: record.meta.document_id }));
      };
      label.append(input);
      grid.append(label);
    }
  }
  if (['transports', 'packing_lists'].includes(family))
    grid.append(
      node(
        'p',
        'Đơn vị trọng lượng trên chứng từ: ' + (value(record.weight_unit) || 'Chưa xác minh'),
        'muted',
      ),
    );
  detail.append(grid);
  if (family === 'invoices' || family === 'packing_lists') {
    doc.items ??= [];
    const rows = node('div');
    detail.append(node('h3', 'Dòng hàng đọc từ chứng từ — không tự lấy từ tờ khai'), rows);
    const keys =
      family === 'invoices'
        ? ['item_number', 'item_code', 'description', 'quantity', 'unit', 'unit_price', 'amount', 'origin']
        : ['item_code', 'description', 'quantity', 'unit', 'package_number', 'gross_weight', 'net_weight'];
    itemEditor(rows, doc.items, keys, record.meta.document_id);
  }
  const ack = document.createElement('input');
  ack.type = 'checkbox';
  ack.checked = !record.meta.requires_review;
  ack.onchange = () => (record.meta.requires_review = !ack.checked);
  const al = node('label', 'Tôi đã xử lý sai lệch và đối chiếu lại với tệp gốc', 'checklabel');
  al.prepend(ack);
  detail.append(
    al,
    node(
      'p',
      'Đề nghị sửa nguồn cần mã người duyệt. Các giá trị gốc tiếp tục được đối soát cho tới khi xử lý lại nguồn.',
      'muted',
    ),
  );
  card.append(detail);
}
function renderDeclItems() {
  dossier.declaration ??= { actor: $('actor').value.trim(), canonical: {}, version: 1 };
  const declaration = dossier.declaration;
  declaration.canonical ??= {};
  declaration.canonical.items ??= [];
  const box = $('declItems');
  box.replaceChildren(node('h3', 'Dòng hàng tờ khai — nhập theo quyết định người khai'));
  rowIdentifiers = new WeakMap();
  for (const item of declaration.canonical.items) {
    const ref = value(item.line_reference).trim();
    if (ref && Object.hasOwn(declaration.item_identifiers ?? {}, ref))
      rowIdentifiers.set(item, { ...declaration.item_identifiers[ref] });
  }
  itemEditor(
    box,
    declaration.canonical.items,
    ['line_reference', 'description', 'quantity', 'unit', 'item_value', 'origin', 'hs_code'],
    null,
    (grid, item) => {
      if (!rowIdentifiers.has(item)) rowIdentifiers.set(item, {});
      const details = rowIdentifiers.get(item);
      editField(grid, 'Mã hàng khai', details.item_code, (v) => (details.item_code = v));
      editField(grid, 'Model khai', details.model, (v) => (details.model = v));
      const label = node('label', 'Số giấy phép / kiểm tra chuyên ngành (phân cách ;)');
      const input = document.createElement('input');
      input.value = (item.permit_references ?? []).map(value).join('; ');
      input.oninput = () =>
        (item.permit_references = input.value
          .split(';')
          .filter((v) => v.trim())
          .map(manual));
      label.append(input);
      grid.append(label);
    },
  );
}
function catalogEditor(container, key, title, left, right) {
  const entries = node('div'),
    add = node('button', '+ Thêm mục', 'secondary');
  entries.dataset.catalog = key;
  function insert(a = '', b = '') {
    const row = node('div', undefined, 'pair'),
      code = node('input'),
      name = node('input'),
      remove = node('button', 'Bỏ', 'secondary');
    code.placeholder = left;
    name.placeholder = right;
    code.setAttribute('aria-label', title + ' · ' + left);
    name.setAttribute('aria-label', title + ' · ' + right);
    code.value = a;
    name.value = b;
    remove.onclick = () => {
      row.remove();
      changed();
    };
    row.append(code, name, remove);
    entries.append(row);
    return code;
  }
  for (const [code, name] of Object.entries(dossier[key] ?? {})) insert(code, name);
  add.onclick = () => {
    insert().focus();
    changed();
  };
  container.append(node('h3', title), entries, add);
}
function readCatalogs() {
  const catalogs = {};
  for (const entries of document.querySelectorAll('[data-catalog]')) {
    const values = Object.create(null);
    for (const row of entries.children) {
      const [key, label] = row.querySelectorAll('input');
      const code = key.value.trim();
      if (!code || !label.value.trim() || Object.hasOwn(values, code)) {
        const details = entries.closest('details');
        if (details) details.open = true;
        showPanel('declaration', key);
        throw Error('Danh mục cần đủ mã và tên. Không nhập trùng khóa.');
      }
      values[code] = label.value;
    }
    catalogs[entries.dataset.catalog] = values;
  }
  Object.assign(dossier, catalogs);
}
function renderContext() {
  const box = $('contextReview');
  box.replaceChildren(node('h3', 'Tính áp dụng và khoản chi phí đã bao gồm'));
  const grid = node('div', undefined, 'grid');
  dossier.conditional_requirements ??= {};
  dossier.applicability_evidence ??= {};
  for (const [key, label] of [
    ['certificate_of_origin', 'C/O'],
    ['permits', 'Giấy phép'],
    ['specialized_inspection', 'Kiểm tra chuyên ngành'],
  ]) {
    const l = node('label', label + ' có áp dụng cho lô hàng?');
    const select = document.createElement('select');
    for (const [v, t] of [
      ['', 'Chưa xác định — cần xác minh'],
      ['true', 'Có yêu cầu'],
      ['false', 'Không áp dụng, có căn cứ'],
    ])
      select.add(new Option(t, v));
    select.value =
      dossier.conditional_requirements[key] === undefined || dossier.conditional_requirements[key] === null
        ? ''
        : String(dossier.conditional_requirements[key]);
    select.onchange = () =>
      (dossier.conditional_requirements[key] = select.value === '' ? null : select.value === 'true');
    l.append(select);
    grid.append(l);
    const e = node('label', 'Căn cứ áp dụng / không áp dụng ' + label);
    const input = document.createElement('input');
    input.value = dossier.applicability_evidence[key] ?? '';
    input.oninput = () => (dossier.applicability_evidence[key] = input.value);
    e.append(input);
    grid.append(e);
  }
  dossier.included_costs ??= {};
  for (const [key, label] of [
    ['freight', 'Cước'],
    ['insurance', 'Phí bảo hiểm'],
  ]) {
    const l = node('label', label + ' đã nằm trong giá hóa đơn?');
    const select = document.createElement('select');
    for (const [v, t] of [
      ['', 'Chưa rõ'],
      ['true', 'Đã bao gồm'],
      ['false', 'Chưa bao gồm'],
    ])
      select.add(new Option(t, v));
    select.value =
      dossier.included_costs[key] === undefined || dossier.included_costs[key] === null
        ? ''
        : String(dossier.included_costs[key]);
    select.onchange = () =>
      (dossier.included_costs[key] = select.value === '' ? null : select.value === 'true');
    l.append(select);
    grid.append(l);
  }
  dossier.cost_kinds ??= {};
  const l = node('label', 'Khoản bảo hiểm nguồn là loại nào?');
  const select = document.createElement('select');
  for (const [v, t] of [
    ['', 'Chưa xác định'],
    ['PREMIUM', 'Phí bảo hiểm — premium'],
    ['INSURED_VALUE', 'Giá trị được bảo hiểm — không được cộng như phí'],
  ])
    select.add(new Option(t, v));
  select.value = dossier.cost_kinds.insurance ?? '';
  select.onchange = () => (dossier.cost_kinds.insurance = select.value);
  l.append(select);
  grid.append(l);
  for (const [key, label] of [
    ['context_catalog_version', 'Phiên bản danh mục loại hình và cơ quan'],
    ['context_catalog_evidence', 'Nguồn và căn cứ phê duyệt danh mục'],
    ['location_catalog_evidence', 'Nguồn danh mục địa điểm đường biển'],
  ]) {
    const l = node('label', label);
    const input = document.createElement('input');
    input.value = dossier[key] ?? '';
    l.hidden = key === 'location_catalog_evidence' && dossier.mode !== 'SEA' && !input.value;
    input.oninput = () => (dossier[key] = input.value || null);
    l.append(input);
    grid.append(l);
  }
  const definition = node('label', 'Xác nhận danh mục đường biển áp dụng đúng chỉ tiêu địa điểm xếp hàng');
  const confirm = document.createElement('input');
  confirm.type = 'checkbox';
  confirm.checked = dossier.location_field_definition === 'SEA_DECLARATION_LOADING_PLACE';
  confirm.onchange = () =>
    (dossier.location_field_definition = confirm.checked ? 'SEA_DECLARATION_LOADING_PLACE' : null);
  definition.prepend(confirm);
  definition.className = 'checklabel';
  definition.hidden = dossier.mode !== 'SEA' && !dossier.location_field_definition;
  grid.append(definition);
  box.append(grid);
  catalogEditor(box, 'declaration_type_catalog', 'Danh mục loại hình', 'Mã loại hình', 'Tên loại hình');
  catalogEditor(box, 'customs_office_catalog', 'Danh mục cơ quan hải quan', 'Mã cơ quan', 'Tên cơ quan');
}
async function renderExclusions() {
  const box = $('excludedReview');
  box.replaceChildren();
  if (!sid) return;
  const all = [...sourcePanels.values()].map((p) => p.source);
  const included = new Set(
    ['invoices', 'packing_lists', 'transports', 'arrival_notices', 'supporting_documents'].flatMap((k) =>
      (dossier[k] ?? []).map((r) => r.meta.document_id),
    ),
  );
  dossier.excluded_documents ??= {};
  for (const doc of all.filter((d) => !included.has(d.document_id))) {
    if (!box.childNodes.length)
      box.append(
        node('h2', 'Tệp chưa đưa vào đối chiếu'),
        node('p', 'Phải có chứng từ phù hợp hoặc ghi rõ căn cứ loại từng tệp trước khi lưu.'),
      );
    const l = node('label', 'Tệp: ' + doc.original_filename + ' — lý do loại trừ / bản không còn hiệu lực');
    const input = document.createElement('input');
    input.value = dossier.excluded_documents[doc.document_id] ?? '';
    input.placeholder = 'Để trống sẽ chặn kiểm tra. Ghi căn cứ, không tự chọn bản upload mới nhất.';
    input.oninput = () => {
      if (input.value.trim()) dossier.excluded_documents[doc.document_id] = input.value.trim();
      else delete dossier.excluded_documents[doc.document_id];
    };
    l.append(input);
    box.append(l);
    const restore = node('button', 'Đưa chứng từ này vào hồ sơ', 'secondary');
    restore.onclick = () =>
      action(async () => {
        assemble(false);
        const candidate = await api(base() + '/draft/candidate');
        const family = sourceFamilies.find((key) =>
          candidate[key]?.some((record) => record.meta.document_id === doc.document_id),
        );
        if (!family) throw Error('Chưa có bản trích xuất dùng được. Hãy trích xuất chứng từ trước.');
        const record = candidate[family].find((record) => record.meta.document_id === doc.document_id);
        dossier[family] ??= [];
        dossier[family].push(record);
        delete dossier.excluded_documents[doc.document_id];
        changed();
        renderDraft();
      });
    box.append(restore);
  }
  if (!$('sourceReview').children.length)
    $('sourceReview').append(
      node('p', 'Chưa có nguồn để xác minh. Tải và trích xuất chứng từ ở bước 1.', 'notice'),
    );
}
function assemble(requireActor = true) {
  readCatalogs();
  if (!dossier) throw Error('Chưa có hồ sơ.');
  const actor = $('actor').value.trim();
  if (requireActor && !actor) throw Error('Nhập người thực hiện.');
  let dec = dossier.declaration ?? { actor, canonical: {}, version: 1 };
  dec.actor = actor;
  dec.canonical ??= {};
  for (const [key] of fieldDefs) {
    const v = $('decl_' + key).value;
    if (canonicalNames.has(key)) dec.canonical[key] = manual(v);
    else if (['containers', 'seals', 'origin_certificate_references'].includes(key))
      dec[key] = v
        .split(';')
        .filter((x) => x.trim())
        .map(manual);
    else if (key === 'invoice_references')
      dec.canonical.invoice_references = v
        .split(';')
        .filter((x) => x.trim())
        .map(manual);
    else if (key.startsWith('importer_') || key.startsWith('exporter_')) {
      const role = key.split('_')[0];
      dec.canonical[role] ??= {};
      dec.canonical[role][key.endsWith('_name') ? 'name' : 'tax_id'] = manual(v);
    } else if (key !== 'invoice_date') dec[key] = manual(v);
  }
  const dates = $('decl_invoice_date').value.trim();
  const parsedDates = Object.create(null);
  if (dates) {
    for (const entry of dates.split(';').filter((x) => x.trim())) {
      const parts = entry.split('=').map((x) => x.trim());
      let [ref, date] = parts;
      if (parts.length === 1 && dec.canonical.invoice_references.length === 1) {
        date = ref;
        ref = value(dec.canonical.invoice_references[0]);
      }
      if (parts.length > 2 || !ref || !date || Object.hasOwn(parsedDates, ref)) {
        showPanel('declaration', $('decl_invoice_date'));
        throw Error('Mỗi hóa đơn chỉ nhập một ngày theo mẫu SỐ=YYYY-MM-DD. Kiểm tra mục ' + entry);
      }
      parsedDates[ref] = manual(date);
    }
  }
  dec.invoice_dates = parsedDates;
  dec.value_basis = $('valueBasis').value;
  dec.item_identifiers = Object.create(null);
  for (const item of dec.canonical.items ?? []) {
    const details = rowIdentifiers.get(item);
    if (!details?.item_code && !details?.model) continue;
    const ref = value(item.line_reference).trim();
    if (!ref || Object.hasOwn(dec.item_identifiers, ref))
      throw Error('Mã hàng và model cần số dòng tờ khai xác định và duy nhất.');
    dec.item_identifiers[ref] = details;
  }
  dossier.declaration = dec;
  dossier.relation_evidence = $('relation').value.trim() || null;
  dossier.valuation_evidence = $('valuationEvidence').value.trim() || null;
  dossier.location_catalog_version = $('catalogVersion').value.trim() || null;
  return dossier;
}
function renderEvidence(cell, sources) {
  for (const source of sources ?? []) {
    const panel = sourcePanels.get(source.document_id);
    const location = source.page
      ? 'Trang ' + source.page
      : [source.sheet, source.cell].filter(Boolean).join(' · ');
    const title = [panel?.filename ?? source.document_id, location, source.field_path]
      .filter(Boolean)
      .join(' · ');
    if (panel) {
      const open = node('button', title, 'secondary');
      open.type = 'button';
      open.onclick = () => {
        showPanel('uploads');
        panel.details.open = true;
        panel.details.scrollIntoView({ block: 'center' });
      };
      cell.append(open);
    } else {
      cell.append(node('p', title));
    }
    const raw = source.raw_value;
    cell.append(
      node('div', 'Giá trị: ' + String(source.value ?? '') + (raw != null ? ' · Gốc: ' + raw : ''), 'muted'),
    );
  }
}
const checkNames = {
  'SOURCE-GATES': 'Hiệu lực và phạm vi nguồn',
  'RULE-REGISTRY': 'Bộ quy tắc',
  'SOURCE-CORRECTION': 'Đề nghị sửa nguồn',
  'DF-01': 'Số vận đơn và liên kết lô',
  'DF-02': 'Địa điểm xếp hàng',
  'DF-03': 'Số kiện',
  'DF-04': 'Trọng lượng cả bì',
  'DF-05': 'Số kiện',
  'DF-06': 'Trọng lượng cả bì',
  'DF-07': 'Tàu và chuyến tàu',
  'DF-08': 'Chuyến bay',
  'DF-09': 'Ngày đến',
  'DF-10': 'Container',
  'DF-10-SEALS': 'Số niêm phong',
  'DF-11': 'Người nhập khẩu',
  'DF-12': 'Người xuất khẩu',
  'DF-13': 'Liên kết hóa đơn',
  'DF-14': 'Ngày hóa đơn',
  'DF-15': 'Tiền tệ',
  'DF-16': 'Điều kiện giao hàng',
  'DF-17': 'Tổng trị giá',
  'DF-18': 'Cước vận chuyển',
  'DF-19': 'Phí bảo hiểm',
  'DF-20': 'Tỷ giá',
  'DF-21': 'Số lượng và đơn vị',
  'DF-22': 'Mô tả và xuất xứ',
  'DF-22-IDENTIFIER': 'Mã hàng và model',
  'DF-23': 'Hình thức mã HS',
  'DF-24': 'Chứng từ có điều kiện',
  'DF-25': 'Loại hình và cơ quan hải quan',
  'DF-26': 'Thành tiền',
  'DF-26-TAX': 'Thuế',
};
const targets = {
  'DF-01': 'bill_number',
  'DF-02': 'loading_place_code',
  'DF-03': 'actual_pieces',
  'DF-04': 'gross_weight',
  'DF-05': 'actual_pieces',
  'DF-06': 'gross_weight',
  'DF-07': 'vessel',
  'DF-08': 'flight',
  'DF-09': 'eta',
  'DF-10': 'containers',
  'DF-10-SEALS': 'seals',
  'DF-11': 'importer_name',
  'DF-12': 'exporter_name',
  'DF-13': 'invoice_references',
  'DF-14': 'invoice_date',
  'DF-15': 'currency',
  'DF-16': 'delivery_term',
  'DF-17': 'total_value',
  'DF-18': 'freight',
  'DF-19': 'insurance',
  'DF-25': 'declaration_type',
};
const translations = {
  READY: 'Sẵn sàng',
  BLOCK: 'Đang chặn',
  PASS: 'Đạt',
  RECONCILED: 'Đã đối soát',
  OPEN: 'Còn sai lệch',
  OPEN_ACCEPTED: 'Đã duyệt ngoại lệ',
  NOT_CHECKED: 'Chưa đủ căn cứ',
  NOT_APPLICABLE: 'Không áp dụng',
  ERROR: 'Sai lệch',
  WARNING: 'Cảnh báo',
  NEEDS_REVIEW: 'Cần xác minh',
};
function readable(v) {
  if (v == null) return '—';
  if (typeof v !== 'object') return String(v);
  if (Array.isArray(v)) return v.map(readable).join(', ');
  return Object.entries(v)
    .map(([k, x]) => (itemNames[k] ?? k) + ' · ' + readable(x))
    .join(' | ');
}
function renderReport(data) {
  showPanel('results');
  const r = data.report ?? data,
    area = $('report'),
    findings = r.checks ?? [];
  area.replaceChildren();
  if (data.stale)
    area.append(
      node('p', 'Báo cáo cũ. Hai kết quả chi tiết thuộc lần kiểm tra trước. Hãy kiểm tra lại.', 'notice'),
    );
  const metrics = node('div', undefined, 'metrics');
  for (const [label, v] of [
    ['Trạng thái hồ sơ', data.effective_readiness ?? r.readiness],
    ['Tuân thủ tờ khai', r.declaration_compliance],
    ['Đối soát chứng từ', r.document_reconciliation],
  ]) {
    const card = node('div', label);
    card.append(node('strong', translations[v] ?? v), node('small', v));
    if (!data.stale && ['READY', 'PASS', 'RECONCILED'].includes(v)) card.classList.add('ready');
    else if (['BLOCK', 'OPEN'].includes(v)) card.classList.add('blocked');
    metrics.append(card);
  }
  area.append(
    node(
      'p',
      'Bản ' + data.draft_version + ' · ' + dateText(r.created_at) + ' · ' + r.policy_version,
      'hint',
    ),
    metrics,
  );
  const info = node('details');
  info.append(
    node('summary', 'Phạm vi và giới hạn kiểm tra'),
    node(
      'p',
      'Kết quả theo chính sách nội bộ. Chỉ kiểm tra hình thức mã HS. Người khai xác minh việc phân loại, danh mục và hiệu lực chứng từ. Hệ thống không truyền tờ khai.',
    ),
  );
  for (const note of r.limitations ?? []) info.append(node('p', note, 'muted'));
  info.append(node('pre', JSON.stringify(r.coverage, null, 2)));
  area.append(info);
  const bar = node('div', undefined, 'toolbar'),
    select = node('select'),
    query = node('input'),
    amount = node('strong');
  select.setAttribute('aria-label', 'Lọc kết quả');
  for (const [key, label] of [
    ['all', 'Tất cả kết quả'],
    ['blocked', 'Vấn đề trọng yếu'],
    ['ERROR', 'Sai lệch'],
    ['NOT_CHECKED', 'Chưa kiểm tra'],
    ['PASS', 'Đạt'],
  ])
    select.add(new Option(label, key));
  query.type = 'search';
  query.placeholder = 'Tìm trường, mã, dòng hoặc tên tệp';
  query.setAttribute('aria-label', query.placeholder);
  const box = node('label', undefined, 'search');
  box.append(query);
  bar.append(amount, box, select);
  area.append(bar);
  const groups = [
    ['Sai lệch cần xử lý', (c) => c.status === 'ERROR' && !c.accepted_exception_id, true],
    ['Thiếu bằng chứng hoặc chưa kiểm tra được', (c) => c.status === 'NOT_CHECKED', true],
    ['Sai lệch đã được chấp thuận', (c) => c.status === 'ERROR' && c.accepted_exception_id, false],
    ['Đã đối chiếu', (c) => c.status === 'PASS', false],
    ['Không áp dụng', (c) => c.status === 'NOT_APPLICABLE', false],
    ['Cần xem lại', (c) => !['ERROR', 'NOT_CHECKED', 'PASS', 'NOT_APPLICABLE'].includes(c.status), true],
  ];
  const filters = [];
  for (const [title, match, expanded] of groups) {
    const rows = findings.filter(match);
    if (!rows.length) continue;
    const group = node('details'),
      summary = node('summary'),
      scroll = node('div', undefined, 'scroll');
    const table = node('table'),
      head = node('tr');
    for (const name of ['Chỉ tiêu', 'Kết quả', 'Tờ khai', 'Giá trị yêu cầu', 'Bằng chứng', 'Xử lý'])
      head.append(node('th', name));
    table.append(head);
    scroll.append(table);
    group.append(summary, scroll);
    area.append(group);
    const entries = rows.map((check) => {
      const row = node('tr'),
        ref = check.calculation?.line_reference,
        field = check.field_id;
      const name = node('td', checkNames[field] ?? field);
      if (ref) name.append(node('strong', ' · Dòng ' + ref));
      name.append(
        node(
          'small',
          field + ' · ' + ({ A: 'Giữa chứng từ', B: 'Tờ khai', C: 'Điều kiện' }[check.lane] ?? ''),
          'muted',
        ),
      );
      const status = node('td'),
        critical =
          check.critical && ['NOT_CHECKED', 'ERROR'].includes(check.status) && !check.accepted_exception_id;
      status.append(
        node('span', translations[check.status] ?? check.status, 'badge ' + check.status),
        node('small', check.status),
      );
      if (critical) status.append(node('strong', 'Trọng yếu'));
      const required = node('td', readable(check.required_value));
      if (check.required_source)
        required.append(
          node('small', sourcePanels.get(check.required_source)?.filename ?? check.required_source),
        );
      const sources = node('td'),
        expand = node('details');
      if (check.source_values.length) {
        expand.append(node('summary', check.source_values.length + ' giá trị'));
        expand.ontoggle = () => {
          if (expand.open && expand.children.length === 1) renderEvidence(expand, check.source_values);
        };
        sources.append(expand);
      } else sources.textContent = '—';
      const notes = node('td'),
        explain = node('details');
      explain.append(
        node('summary', 'Chi tiết'),
        node('small', check.rule_id + ' · ' + check.severity),
        node('p', check.reason),
        node('p', check.next_action),
      );
      if (check.calculation) explain.append(node('pre', JSON.stringify(check.calculation, null, 2)));
      if (check.accepted_exception_id) notes.append(node('p', 'Ngoại lệ ' + check.accepted_exception_id));
      if (!data.stale && critical) {
        const source = check.lane === 'A' || field.startsWith('SOURCE');
        const fix = node('button', source ? 'Xem nguồn' : 'Xem tờ khai', 'secondary');
        fix.onclick = () => {
          if (source) {
            showPanel('sources');
            return;
          }
          const fieldInput = $('decl_' + targets[field]);
          if (ref || ['DF-21', 'DF-22', 'DF-23', 'DF-26'].includes(field)) {
            const search = $('declItems').querySelector('input[type=search]');
            search.value = '';
            search.oninput();
            const row = [...$('declItems').querySelectorAll('[data-field=line_reference]')]
              .find((i) => i.value.trim() === ref)
              ?.closest('tr');
            const mismatch = ['quantity', 'unit', 'description', 'origin'].find(
              (name) => check.declaration_value?.[name] !== check.required_value?.[name],
            );
            const key = mismatch ?? (field === 'DF-26' ? 'item_value' : 'line_reference');
            const input = row?.querySelector('[data-field=' + key + ']');
            showPanel('declaration', input ?? search);
          } else showPanel('declaration', fieldInput?.parentElement.hidden ? null : fieldInput);
        };
        notes.append(fix);
      }
      notes.append(explain);
      row.append(name, status, node('td', readable(check.declaration_value)), required, sources, notes);
      table.append(row);
      const text = [
        field,
        checkNames[field],
        ref && 'dòng ' + ref,
        check.rule_id,
        check.reason,
        ...check.source_values.map((s) => sourcePanels.get(s.document_id)?.filename),
      ]
        .join(' ')
        .toLocaleLowerCase('vi');
      return { row, text, critical, status: check.status };
    });
    filters.push((type, text) => {
      let count = 0;
      for (const e of entries) {
        e.row.hidden =
          !(type === 'all' || type === e.status || (type === 'blocked' && e.critical)) ||
          !e.text.includes(text);
        if (!e.row.hidden) count++;
      }
      summary.textContent = title + ' (' + count + ')';
      group.hidden = !count;
      group.open = expanded || !!text || type !== 'all';
      return count;
    });
  }
  query.oninput = select.onchange = () => {
    amount.textContent =
      filters.reduce((n, fn) => n + fn(select.value, query.value.trim().toLocaleLowerCase('vi')), 0) +
      ' phép kiểm';
  };
  query.oninput();
  if (data.stale || data.draft_version !== version) return;
  for (const finding of r.checks ?? []) {
    if (!finding.exception_values || finding.accepted_exception_id) continue;
    const form = node('details');
    form.append(
      node('summary', 'Đề nghị xác nhận khác biệt ' + finding.field_id + ' · ' + finding.finding_key),
    );
    const reason = document.createElement('input');
    reason.maxLength = 2000;
    const evidence = document.createElement('input');
    evidence.maxLength = 2000;
    const reasonLabel = node('label', 'Lý do khác biệt hợp lệ');
    reasonLabel.append(reason);
    const evidenceLabel = node('label', 'Tham chiếu bằng chứng');
    evidenceLabel.append(evidence);
    const send = node('button', 'Lưu đề nghị');
    send.onclick = () =>
      action(async () => {
        if (!reason.value.trim() || !evidence.value.trim())
          throw Error('Nhập lý do và tham chiếu bằng chứng.');
        await api(base() + '/exceptions/request', {
          method: 'POST',
          headers: draftHeaders(),
          body: JSON.stringify({
            report_id: data.report_id,
            finding_key: finding.finding_key,
            actor: $('actor').value.trim(),
            reason: reason.value,
            evidence: evidence.value,
          }),
        });
        await load();
      });
    form.append(reasonLabel, evidenceLabel, send);
    area.append(form);
  }
}
function renderExceptionRequests() {
  const area = $('exceptionReview');
  area.replaceChildren();
  for (const request of dossier.exceptions ?? []) {
    const card = node('details');
    const status = request.authority_confirmed ? 'Đã ghi nhận phê duyệt' : 'Chờ người có thẩm quyền';
    card.append(node('summary', request.field_ids.join(', ') + ' · ' + status));
    card.append(
      node(
        'pre',
        JSON.stringify(
          {
            values: request.differing_values,
            reason: request.reason,
            evidence: request.evidence,
            reviewer: request.authority_confirmed ? request.accepted_by : null,
          },
          null,
          2,
        ),
        'fieldlist',
      ),
    );
    if (!request.authority_confirmed) {
      const credential = document.createElement('input');
      credential.type = 'password';
      credential.autocomplete = 'off';
      const label = node('label', 'Mã xác thực người duyệt');
      label.append(credential);
      const accept = node('button', 'Xác nhận khác biệt và chạy lại');
      accept.onclick = () =>
        action(async () => {
          if (dirty) throw Error('Hãy lưu bản nháp trước khi duyệt.');
          const token = credential.value;
          credential.value = '';
          if (!token) throw Error('Nhập mã xác thực người duyệt đã được cấu hình.');
          await api(base() + '/exceptions/accept', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
            body: JSON.stringify({ expected_version: version, exception_id: request.exception_id }),
          });
          await load();
          renderReport(await api(reportPath('/checks'), { method: 'POST' }));
        });
      card.append(label, accept);
    }
    area.append(card);
  }
}
const fieldGroups = [
  [
    'Thông tin vận chuyển',
    [
      'bill_number',
      'actual_pieces',
      'package_type',
      'gross_weight',
      'weight_unit',
      'flight',
      'vessel',
      'voyage',
      'eta',
      'actual_arrival',
      'containers',
      'seals',
      'loading_place_name',
      'loading_place_code',
    ],
  ],
  [
    'Hóa đơn và trị giá',
    [
      'invoice_references',
      'invoice_date',
      'currency',
      'total_value',
      'delivery_term',
      'freight',
      'insurance',
    ],
  ],
  [
    'Các bên và thông tin khai báo',
    [
      'importer_name',
      'importer_tax_id',
      'exporter_name',
      'exporter_tax_id',
      'declaration_type',
      'customs_office',
      'origin_certificate_references',
    ],
  ],
];
for (const [title, keys] of fieldGroups) {
  const section = node('section'),
    grid = node('div', undefined, 'grid');
  section.append(node('h2', title), grid);
  for (const key of keys) {
    const label = node('label', fieldDefs.find(([k]) => k === key)[1]),
      input = node('input');
    input.id = 'decl_' + key;
    input.autocomplete = 'off';
    label.append(input);
    grid.append(label);
  }
  $('declarationForm').append(section);
}
function showMode() {
  const excluded =
    dossier.mode === 'AIR'
      ? ['vessel', 'voyage', 'containers', 'seals', 'loading_place_name', 'loading_place_code']
      : ['flight'];
  for (const [key] of fieldDefs) {
    const field = $('decl_' + key);
    field.parentElement.hidden = excluded.includes(key) && !field.value;
  }
  $('catalog').closest('details').hidden =
    dossier.mode !== 'SEA' &&
    !dossier.location_catalog_version &&
    !Object.keys(dossier.location_catalog ?? {}).length;
}
$('upload').onclick = () =>
  action(async () => {
    const files = [...$('files').files];
    if (!files.length) throw Error('Hãy chọn tệp cần tải.');
    $('report').replaceChildren();
    try {
      for (const [index, f] of files.entries()) {
        tell('Đang tải ' + (index + 1) + ' / ' + files.length + ' · ' + f.name);
        const form = new FormData();
        form.append('file', f);
        await api('/shipments/' + encodeURIComponent(sid) + '/documents', { method: 'POST', body: form });
      }
      $('files').value = '';
    } finally {
      await docs();
      await renderExclusions();
    }
    $('report').replaceChildren(node('p', 'Có nguồn mới: cần trích xuất và kiểm tra lại.', 'notice'));
    return 'Đã tải ' + files.length + ' tệp. Chọn Trích xuất chứng từ để tiếp tục.';
  });
$('process').onclick = () =>
  action(async () => {
    if (!sourcePanels.size) throw Error('Hãy tải tệp lên trước khi trích xuất.');
    if ((sourceFamilies.some((f) => dossier[f]?.length) || !$('processResult').hidden) && !reprocessWarning())
      return;
    const current = assemble(false);
    changed();
    tell('Đang đọc và phân loại chứng từ…');
    const data = await api(base() + '/process', { method: 'POST' });
    for (const family of sourceFamilies) {
      const prior = new Map(
        (current[family] ?? [])
          .filter((r) => r.meta.extraction_id)
          .map((record) => [record.meta.document_id + '|' + record.meta.extraction_id, record]),
      );
      current[family] = data.candidate[family]
        .filter((record) => !Object.hasOwn(current.excluded_documents ?? {}, record.meta.document_id))
        .map((record) => prior.get(record.meta.document_id + '|' + record.meta.extraction_id) ?? record);
    }
    dossier = current;
    renderDraft();
    $('report').replaceChildren(
      node(
        'p',
        'Nguồn vừa được xử lý. Xác minh các bản trích xuất, lưu hồ sơ rồi chạy lại kiểm tra.',
        'notice',
      ),
    );
    $('processResult').hidden = false;
    const kinds = {
      GOODS_LIST: 'Bảng kê hàng',
      PRINTED_DECLARATION: 'Bản in tờ khai',
      COMMERCIAL_INVOICE: 'Hóa đơn',
      PACKING_LIST: 'Phiếu đóng gói',
      BILL_OF_LADING: 'Vận đơn biển',
      AIR_WAYBILL: 'Vận đơn hàng không',
      ARRIVAL_NOTICE: 'Thông báo hàng đến',
      CERTIFICATE_OF_ORIGIN: 'C/O',
      UNKNOWN: 'Chưa xác định',
    };
    const results = data.outcomes.map((row) => {
      const message =
        row.code === 'CONFIRM_DECLARATION_PREVIEW'
          ? 'Mở mục nhập dòng hàng từ Excel ở bước 3 để đối chiếu.'
          : row.status === 'EXTRACTED'
            ? 'Đã đọc. Hãy kiểm tra bản đang có hiệu lực.'
            : 'Cần kiểm tra lại tệp và loại chứng từ.';
      return node(
        'p',
        (sourcePanels.get(row.document_id)?.filename ?? row.document_id) +
          ' · ' +
          (kinds[row.kind] ?? row.kind ?? 'Chưa đọc được') +
          ' · ' +
          message,
      );
    });
    const detail = node('details');
    detail.append(
      node('summary', 'Chi tiết kỹ thuật'),
      node('pre', JSON.stringify(data.outcomes, null, 2), 'fieldlist'),
    );
    $('processResult').replaceChildren(...results, detail);
    await docs();
    $('processResult').scrollIntoView({ block: 'center' });
  });
$('save').onclick = () =>
  action(async () => {
    if (!$('actor').value.trim()) {
      showPanel('sources', $('actor'));
      throw Error('Nhập tên người thực hiện để lưu bản nháp.');
    }
    const missing = [...$('excludedReview').querySelectorAll('input')].find((input) => !input.value.trim());
    if (missing) {
      showPanel('sources', missing);
      throw Error('Cần ghi căn cứ loại tệp hoặc đưa tệp vào đối chiếu.');
    }
    const body = { expected_version: version, actor: $('actor').value.trim(), dossier: assemble() };
    const headers = draftHeaders();
    const saved = await api(base() + '/draft', { method: 'PUT', headers, body: JSON.stringify(body) });
    version = saved.version;
    dossier = saved.dossier;
    dirty = false;
    renderDraft();
    $('report').replaceChildren(
      node('p', 'Đã lưu bản mới. Chạy kiểm tra để có báo cáo hiện hành.', 'notice'),
    );
    return 'Đã lưu bản ' + version + '. Chọn Chạy kiểm tra để cập nhật kết quả.';
  });
$('reload').onclick = () => action(() => mayDiscard() && load());
$('check').onclick = () =>
  action(async () => {
    renderReport(await api(reportPath('/checks'), { method: 'POST' }));
  });
$('getReport').onclick = () => action(async () => renderReport(await api(reportPath('/report'))));
async function downloadReport(suffix, filename) {
  const response = await fetch(reportPath(suffix));
  if (!response.ok) {
    let detail;
    try {
      detail = (await response.json()).detail;
    } catch {}
    throw Error(detail ?? 'Không tải được báo cáo.');
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
$('export').onclick = () => action(() => downloadReport('/export', 'customs-check-report.json'));
$('exportExcel').onclick = () => action(() => downloadReport('/export.xlsx', 'customs-check-report.xlsx'));
function applyData(input) {
  if (
    input?.mode !== dossier.mode ||
    input.scope !== sid ||
    !sourceFamilies.every((key) => Array.isArray(input[key]))
  )
    throw Error('Dữ liệu không đúng hồ sơ đang mở hoặc thiếu danh sách nguồn.');
  const original = assemble(false);
  try {
    dossier = input;
    renderDraft();
    changed();
  } catch (e) {
    dossier = original;
    renderDraft();
    throw Error('Không đọc được cấu trúc bản nháp.');
  }
}
$('editJson').onclick = () =>
  action(async () => {
    $('draftJson').value = JSON.stringify(assemble(), null, 2);
  });
$('applyJson').onclick = () =>
  action(async () => {
    applyData(JSON.parse($('draftJson').value));
  });
$('importJson').onchange = () =>
  action(async () => {
    const file = $('importJson').files[0];
    if (!file) return;
    if (file.size > 10000000) throw Error('JSON tối đa 10 MB.');
    applyData(JSON.parse(await file.text()));
  });
action(refresh);
