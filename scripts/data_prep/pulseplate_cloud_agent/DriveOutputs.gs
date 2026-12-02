/* Validate untrusted artifacts, then publish to the fixed folder with readback. */
function bytesStart_(bytes, signature) {
  return signature.every((value, i) => (bytes[i] & 255) === value);
}
const APPROVED_REFERENCE_LINKS_ = Object.freeze({
  USDA: {title: 'USDA FoodData Central', url: 'https://fdc.nal.usda.gov/'},
  CNF: {title: 'Canadian Nutrient File', url: 'https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/nutrient-data/canadian-nutrient-file-about-us.html'},
  OFF: {title: 'Open Food Facts', url: 'https://world.openfoodfacts.org/'}
});
function validatedFindings_(bytes) {
  let value;
  try { value = JSON.parse(utf8Text_(bytes)); } catch (_) { throw new Error('PROVIDER_INVALID'); }
  if (!value || Object.keys(value).sort().join(',') !== 'field,limit,operation,sourceIds,version' ||
      value.version !== 2 || !['blank_verification', 'missing_nutrients', 'min', 'max', 'top', 'unsupported'].includes(value.operation) ||
      !Array.isArray(value.sourceIds) ||
      value.sourceIds.length > 3 || new Set(value.sourceIds).size !== value.sourceIds.length ||
      value.sourceIds.some((id) => !Object.prototype.hasOwnProperty.call(APPROVED_REFERENCE_LINKS_, id))) {
    throw new Error('PROVIDER_INVALID');
  }
  if (['blank_verification', 'unsupported'].includes(value.operation) && value.field !== null) throw new Error('PROVIDER_INVALID');
  if (value.operation === 'missing_nutrients' && value.field !== null && !FOOD_NUMERIC_.includes(value.field)) throw new Error('PROVIDER_INVALID');
  if (['min', 'max', 'top'].includes(value.operation) && !FOOD_NUMERIC_.includes(value.field)) throw new Error('PROVIDER_INVALID');
  if (value.operation === 'top' ? (!Number.isSafeInteger(value.limit) || value.limit < 1 || value.limit > 20) : value.limit !== null) {
    throw new Error('PROVIDER_INVALID');
  }
  return {operation: value.operation, field: value.field, limit: value.limit, sourceIds: value.sourceIds};
}
function validDraftProposal_(bytes, original) {
  const draft = parseFoodCsv_(bytes, ',', MAX_PROJECTED_CSV_BYTES_);
  if (draft.records.length !== original.records.length) throw new Error('PROVIDER_INVALID');
  const byId = new Map(original.records.map((row) => [row.fields['ID продукта'].trim(), row]));
  draft.records.forEach((candidate) => {
    const old = byId.get(candidate.fields['ID продукта'].trim());
    if (!old) throw new Error('PROVIDER_INVALID');
    FOOD_COLUMNS_.forEach((name) => {
      if (FOOD_NUMERIC_.includes(name)) {
        if (candidate.decimals[name] !== old.decimals[name]) throw new Error('PROVIDER_INVALID');
      } else if (candidate.fields[name] !== old.fields[name]) {
        throw new Error('PROVIDER_INVALID');
      }
    });
  });
  return true;
}
function htmlEscape_(value) {
  return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
    .replace(/[\u0000-\u001f\u007f]/g, (char) => '&#' + char.charCodeAt(0) + ';');
}
const MAX_REPORT_HTML_BYTES_ = 65536;
const MAX_REPORT_ROWS_ = 100;
function safeFdcLink_(source, fdc) {
  if (typeof source !== 'string' || typeof fdc !== 'string') return null;
  const match = /^https:\/\/fdc\.nal\.usda\.gov\/food-details\/(\d{1,15})\/nutrients$/.exec(source);
  return match && match[1] === fdc.trim() ? source : null;
}
function nutrientUnit_(field) {
  if (!FOOD_NUMERIC_.includes(field)) throw new Error('PROVIDER_INVALID');
  return field === 'Ккал / 100 г' ? 'ккал/100 г' : field === 'Натрий мг / 100 г' ? 'мг/100 г' : 'г/100 г';
}
function operationLabel_(operation) {
  return {blank_verification: 'Пустая исходная отметка', missing_nutrients: 'Отсутствующие питательные поля',
    min: 'Минимум', max: 'Максимум', top: 'Наибольшие значения', unsupported: 'Нужна ручная интерпретация'}[operation];
}
function analyzeQuestion_(parsed, proposal) {
  const operation = proposal.operation, field = proposal.field;
  const sourceRows = parsed.records;
  let rows = [], matches = 0, unknown = 0, chart = [], noKnown = false;
  if (operation === 'blank_verification') {
    rows = sourceRows.filter((row) => !row.fields['Проверено'].trim())
      .concat(sourceRows.filter((row) => !!row.fields['Проверено'].trim()));
    matches = parsed.blank_source_flags;
    chart = [['заполнена', parsed.row_count - matches], ['пустая', matches]];
  } else if (operation === 'missing_nutrients') {
    rows = sourceRows.filter((row) => field === null ? FOOD_NUMERIC_.some((name) => row.decimals[name] === null) : row.decimals[field] === null);
    matches = rows.length;
    chart = [['есть пропуски', matches], ['пропусков нет', parsed.row_count - matches]];
  } else if (['min', 'max', 'top'].includes(operation)) {
    const known = sourceRows.filter((row) => row.decimals[field] !== null);
    unknown = parsed.row_count - known.length;
    known.sort((a, b) => {
      const cmp = compareDecimals_(a.decimals[field], b.decimals[field]);
      if (cmp) return operation === 'min' ? cmp : -cmp;
      const aid = a.fields['ID продукта'].trim(), bid = b.fields['ID продукта'].trim();
      return aid === bid ? 0 : aid < bid ? -1 : 1;
    });
    if (!known.length) {
      noKnown = true; chart = [['Нет известных значений', 0]];
    } else {
      const threshold = operation === 'top' ? known[Math.min(proposal.limit, known.length) - 1].decimals[field] : known[0].decimals[field];
      rows = known.filter((row) => operation === 'top' ? compareDecimals_(row.decimals[field], threshold) >= 0 :
        compareDecimals_(row.decimals[field], threshold) === 0);
      matches = rows.length;
      chart = rows.slice(0, 20).map((row, index) => ['№' + (index + 1) + ': ' + row.decimals[field], Number(row.decimals[field])]);
    }
  } else {
    chart = [['Нужна ручная интерпретация', 0]];
  }
  return {operation: operation, field: field, limit: proposal.limit, rows: rows, resultCount: matches,
    excludedUnknown: unknown, noKnown: noKnown, chart: chart,
    chartTotal: ['min', 'max', 'top'].includes(operation) && !noKnown ? rows.length : chart.length};
}
function reportRow_(record, numericField, position) {
  const fields = record.fields, flag = fields['Проверено'], blank = !flag.trim();
  const source = fields['Источник'], link = safeFdcLink_(source, fields['FDC ID']);
  const sourceText = htmlEscape_(source);
  const text = (value) => '<span style="white-space:pre-wrap">' + htmlEscape_(value) + '</span>';
  const sourceCell = link ? '<a style="white-space:pre-wrap" href="' + htmlEscape_(link) + '">' + sourceText + '</a>' : text(source);
  const missing = FOOD_NUMERIC_.filter((field) => record.nutrients[field] === null);
  const numeric = numericField ? '<td>' + htmlEscape_(record.decimals[numericField] === null ? 'неизвестно' :
    record.decimals[numericField] + ' ' + nutrientUnit_(numericField)) + '</td><td>' + position + '</td>' : '';
  return {blank: blank, html: '<tr><td>' + text(fields['ID продукта']) + '</td><td>' + text(fields['Продукт']) +
    '</td><td>' + (blank ? 'пустая' : 'заполнена') + ': &quot;' + text(flag) + '&quot;</td><td>' +
    text(fields['FDC ID']) + '</td><td>' + sourceCell + '</td><td>' +
    (fields['Выпуск данных'].trim() ? text(fields['Выпуск данных']) : 'неизвестно') + '</td><td>' +
    (fields['Состояние'].trim() ? text(fields['Состояние']) : 'неизвестно') + ' / 100 г</td><td>' +
    (missing.length ? missing.map(htmlEscape_).join(', ') : 'нет') +
    '</td>' + numeric + '</tr>'};
}
function reportHtml_(parsed, sources, analysis, observed) {
  const numericField = ['min', 'max', 'top'].includes(analysis.operation) ? analysis.field : null;
  const ordered = analysis.rows.map((row, index) => reportRow_(row, numericField, index + 1));
  const blankTotal = ordered.filter((row) => row.blank).length;
  const head = '<!doctype html><html><head><meta charset="utf-8"></head><body><h1>Проверка CSV</h1>' +
    '<p>Данные ниже скопированы из выбранного CSV. Исходная отметка не является научной проверкой; ' +
    'совпадение данных источника неизвестно, решение человека ожидается.</p>' +
    '<p>Неподтверждённая интерпретация модели: ' + htmlEscape_(operationLabel_(analysis.operation)) +
    (analysis.field ? '; поле: ' + htmlEscape_(analysis.field) : '') +
    (analysis.operation === 'top' ? '; верхних позиций: ' + analysis.limit : '') + '.</p>' +
    '<p>Это наблюдение значений в исходных состояниях продуктов, а не сопоставимость сырого и готового продукта или рекомендация.</p>';
  const tableHead = '<table><tr><th>ID продукта</th><th>Название</th><th>Исходное Проверено</th><th>FDC ID</th>' +
    '<th>Исходный Источник</th><th>Выпуск данных</th><th>Состояние / база</th><th>Отсутствующие питательные поля</th>' +
    (numericField ? '<th>Точное значение, ' + htmlEscape_(nutrientUnit_(numericField)) + '</th><th>Номер результата</th>' : '') + '</tr>';
  const tail = '</table><p>Полный черновик CSV с нейтрализацией формул доступен отдельно в файлах задания. ' +
    'Ссылки не подтверждают доступность или совпадение значений.</p>' +
    '<p>Записи USDA, прочитанные через публичный API: ' + ((observed || []).map((source) =>
      '<a href="' + htmlEscape_(source.url) + '">' + htmlEscape_(source.title) + '</a>').join(', ') || 'нет доступных записей') +
    '. Соответствие строке CSV требует сверки.</p>' +
    '<p>Предложенные справочники без подтверждения совпадения: ' + sources.map((source) =>
      '<a href="' + htmlEscape_(source.url) + '">' + htmlEscape_(source.title) + '</a>').join(', ') + '.</p></body></html>';
  const reserve = stringBytes_(head + tableHead + tail).length + 2048;
  const included = []; let used = 0, blankIncluded = 0;
  ordered.forEach((row) => {
    const length = stringBytes_(row.html).length;
    if (included.length >= MAX_REPORT_ROWS_ || used + length + reserve > MAX_REPORT_HTML_BYTES_) return;
    included.push(row.html); used += length; if (row.blank) blankIncluded++;
  });
  const omitted = ordered.length - included.length, blankOmitted = blankTotal - blankIncluded;
  const coverage = analysis.operation === 'blank_verification' ?
    'Всего строк: ' + parsed.row_count + '; показано: ' + included.length + '; пропущено: ' + omitted +
      '. Пустых отметок: ' + parsed.blank_source_flags + '; показано пустых: ' + blankIncluded +
      '; пропущено пустых: ' + blankOmitted + '. Заполненных отметок: ' + (parsed.row_count - parsed.blank_source_flags) + '.' :
    'Всего строк CSV: ' + parsed.row_count + '; выбранных для таблицы: ' + ordered.length + '; показано: ' + included.length +
      '; пропущено из выбранных: ' + omitted + '. Пустых отметок среди выбранных: ' + blankTotal +
      '; показано: ' + blankIncluded + '; пропущено: ' + blankOmitted + '.';
  const details = '<p>' + coverage + '</p>' +
    '<p>Совпавших строк: ' + analysis.resultCount + (numericField ? '; неизвестных значений исключено из сравнения: ' + analysis.excludedUnknown : '') +
    '. График: ' + analysis.chart.length + ' из ' + analysis.chartTotal + ' строк.</p>' +
    (numericField ? '<p>Все равные минимумы или максимумы и равные значения на границе топа сохранены; при равенстве порядок определяется ID. Значения на графике приблизительны; точные десятичные значения приведены в таблице.</p>' : '') +
    (analysis.noKnown ? '<p>Все значения неизвестны; числовой ответ недоступен.</p>' : '') +
    (analysis.operation === 'unsupported' ? '<p>Для этого вопроса нет подтверждённой поддерживаемой операции; требуется проверка человеком.</p>' : '') +
    '<p>' + (omitted ? 'ТАБЛИЦА ЧАСТИЧНАЯ: пропущенные строки смотрите в отдельном CSV.' : 'Все выбранные строки показаны в таблице.') +
    ' Ответ и источники требуют проверки человеком.</p>';
  const html = head + details + tableHead + included.join('') + tail;
  if (stringBytes_(html).length > MAX_REPORT_HTML_BYTES_) throw new Error('CONVERSION_UNAVAILABLE');
  return {html: html, rowsIncluded: included.length, rowsTotal: ordered.length,
    rowsOmitted: omitted, blankIncluded: blankIncluded, blankTotal: blankTotal, blankOmitted: blankOmitted};
}
function ascii_(bytes) { return bytes.map((byte) => (byte & 255) < 128 ? String.fromCharCode(byte & 255) : ' ').join(''); }
function pdfStructure_(bytes) {
  if (!Array.isArray(bytes) || bytes.length < 200 || bytes.length > 2097152 ||
      !bytesStart_(bytes, [37, 80, 68, 70, 45])) return false;
  const text = ascii_(bytes), match = /startxref\s+(\d+)\s+%%EOF\s*$/.exec(text.slice(-2048));
  if (!match || !/\/Root\s+\d+\s+\d+\s+R/.test(text)) return false;
  const offset = Number(match[1]);
  if (!Number.isSafeInteger(offset) || offset < 0 || offset >= bytes.length) return false;
  const xref = text.slice(offset, offset + 512);
  return xref.startsWith('xref') || /^\d+\s+\d+\s+obj\b[\s\S]*\/Type\s*\/XRef\b/.test(xref);
}
function pngCrc_(bytes, start, end) {
  let crc = 0xffffffff;
  for (let i = start; i < end; i++) {
    crc ^= bytes[i] & 255;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}
function pngUint_(bytes, offset) {
  return (((bytes[offset] & 255) * 0x1000000) + ((bytes[offset+1] & 255) << 16) +
    ((bytes[offset+2] & 255) << 8) + (bytes[offset+3] & 255)) >>> 0;
}
function pngStructure_(bytes) {
  if (!Array.isArray(bytes) || bytes.length < 57 || bytes.length > 2097152 ||
      !bytesStart_(bytes, [137, 80, 78, 71, 13, 10, 26, 10])) return false;
  let offset = 8, chunks = 0, data = false, ended = false;
  while (offset + 12 <= bytes.length && chunks < 10000) {
    const length = pngUint_(bytes, offset), end = offset + 12 + length;
    if (end > bytes.length || end < offset || pngCrc_(bytes, offset + 4, end - 4) !== pngUint_(bytes, end - 4)) return false;
    const type = ascii_(bytes.slice(offset + 4, offset + 8));
    if (chunks === 0 && (type !== 'IHDR' || length !== 13 || !pngUint_(bytes, offset + 8) ||
        !pngUint_(bytes, offset + 12) || pngUint_(bytes, offset + 8) > 10000 || pngUint_(bytes, offset + 12) > 10000)) return false;
    if (type === 'IDAT' && length > 0) data = true;
    if (type === 'IEND') { ended = length === 0 && end === bytes.length; break; }
    offset = end; chunks++;
  }
  return data && ended;
}
function generatedBytes_(blob, mime) {
  if (!blob || typeof blob.getContentType !== 'function' || blob.getContentType() !== mime) throw new Error('CONVERSION_UNAVAILABLE');
  const bytes = blob.getBytes();
  if ((mime === 'application/pdf' && !pdfStructure_(bytes)) ||
      (mime === 'image/png' && !pngStructure_(bytes))) throw new Error('CONVERSION_UNAVAILABLE');
  return bytes;
}
function validateOutputs_(output, snapshot, record) {
  const original = snapshot.parsed;
  let proposal = {operation: 'unsupported', field: null, limit: null, sourceIds: []}, proposalStatus = 'VALIDATED_FORMAT';
  let draftStatus = 'VALIDATED_FORMAT';
  try { proposal = validatedFindings_(output['/workspace/outputs/findings.json']); }
  catch (_) { proposalStatus = 'PROPOSAL_REJECTED'; }
  try { validDraftProposal_(output['/workspace/outputs/draft.csv'], parseFoodCsv_(stringBytes_(privateAnalysisCsv_(original)), ',', MAX_PROJECTED_CSV_BYTES_)); }
  catch (_) { draftStatus = 'DRAFT_REJECTED'; }
  if (proposalStatus === 'PROPOSAL_REJECTED') proposal = {operation: 'unsupported', field: null, limit: null, sourceIds: []};
  const sources = proposal.sourceIds.map((id) => APPROVED_REFERENCE_LINKS_[id]);
  const analysis = analyzeQuestion_(original, proposal);
  const report = reportHtml_(original, sources, analysis, observedLinks_(record));
  const findings = {sourceIds: proposal.sourceIds, proposalStatus: proposalStatus, draftStatus: draftStatus,
    operation: analysis.operation, field: analysis.field, limit: analysis.limit, resultCount: analysis.resultCount,
    excludedUnknown: analysis.excludedUnknown, noKnown: analysis.noKnown,
    chartShown: analysis.chart.length, chartTotal: analysis.chartTotal,
    rowsIncluded: report.rowsIncluded, rowsTotal: report.rowsTotal, rowsOmitted: report.rowsOmitted,
    blankIncluded: report.blankIncluded, blankTotal: report.blankTotal, blankOmitted: report.blankOmitted};
  const table = Charts.newDataTable().addColumn(Charts.ColumnType.STRING, 'Категория').addColumn(Charts.ColumnType.NUMBER, 'Значение');
  analysis.chart.forEach((row) => table.addRow(row));
  let pdf, image;
  try {
    pdf = generatedBytes_(HtmlService.createHtmlOutput(report.html).getAs('application/pdf'), 'application/pdf');
    image = generatedBytes_(Charts.newColumnChart().setDataTable(table.build()).setDimensions(640, 360).build().getAs('image/png'), 'image/png');
  } catch (_) { throw new Error('CONVERSION_UNAVAILABLE'); }
  return {findings: findings, files: [
    {name: 'report.pdf', mime: 'application/pdf', bytes: pdf},
    {name: 'chart.png', mime: 'image/png', bytes: image},
    {name: 'draft.csv', mime: 'text/csv', bytes: stringBytes_(safeDraftCsv_(original))}
  ]};
}
function recoveryAccount_(job) {
  if (!job.reservation) throw new Error('ACCOUNT_UNAVAILABLE');
  const account = configuredAccount_(job.reservation.account);
  if (account.project !== job.reservation.project || account.organization !== job.reservation.organization ||
      account.keyDigest !== job.reservation.keyDigest) throw new Error('ACCOUNT_UNAVAILABLE');
  return account;
}
function pausedBeforeMessage_(job) {
  return !!job.bindingsDigest && job.status === 'UNKNOWN' && validId_(job.sessionId) &&
    job.messageIntentAt === undefined && !job.pendingPath && Array.isArray(job.outputs) && !job.outputs.length &&
    ['SESSION_BUDGET_REACHED','SESSION_REQUIRES_ACTION','SESSION_STATE_UNKNOWN'].includes(job.reason);
}
function observePreMessagePause_(job, principal) {
  let account, reason, turnId = null;
  try {
    account = recoveryAccount_(job);
    const session = readBoundSession_(account,job);
    if (session.status === 'failed') {
      if (job.turnId == null || readRootTurn_(account,job)) reason = 'SESSION_FAILED';
    }
    else if (['idle','budget_reached'].includes(session.status)) {
      const root = readRootTurn_(account,job);
      if (root && ['failed','cancelled'].includes(root.status)) { reason = 'TURN_STOPPED'; turnId = root.id; }
    }
  } catch (_) { /* Unavailable or contradictory evidence leaves the reservation held. */ }
  if (!reason) return loadJob_(job.id,principal);
  return withLock_(() => {
    const current = loadJob_(job.id,principal);
    if (!pausedBeforeMessage_(current) || current.sessionId !== job.sessionId || current.turnId !== job.turnId ||
        current.bindingsDigest !== job.bindingsDigest || current.workDigest !== job.workDigest ||
        current.reservation?.account !== account.name || current.reservation.project !== account.project ||
        current.reservation.organization !== account.organization || current.reservation.keyDigest !== account.keyDigest) return current;
    if (turnId) current.turnId = turnId;
    markTerminal_(current,'STOPPED',reason); saveJob_(current); return current;
  });
}
function claimCollection_(id, principal) {
  return withLock_(() => {
    const job = loadJob_(id, principal), now = Date.now();
    if (!recoverableJob_(job) || job.pendingPath || !Array.isArray(job.outputs) || job.outputs.length) return null;
    const token = Utilities.getUuid(), priorStatus = job.status;
    // Preserve the positive send outcome of a previously stored RUNNING job when leaving that state.
    if (priorStatus === 'RUNNING' && Number.isSafeInteger(job.messageIntentAt)) job.messageAcknowledged = true;
    job.status = 'COLLECTING'; job.lease = {token: token, expiresAt: now + 60000};
    saveJob_(job);
    return {job: job, token: token, priorStatus: priorStatus};
  });
}
function updateClaim_(id, principal, token, fn) {
  return withLock_(() => {
    const job = loadJob_(id, principal);
    if (!job.lease || job.lease.token !== token || !Number.isSafeInteger(job.lease.expiresAt) ||
        (job.status !== 'PUBLISHING' && job.lease.expiresAt <= Date.now())) throw new Error('CLAIM_LOST');
    fn(job);
    try { saveJob_(job); } catch (_) { throw new Error('CLAIM_STORAGE_UNCERTAIN'); }
    return job;
  });
}
function publishFile_(jobId, principal, token, output, turnId, findings) {
  updateClaim_(jobId, principal, token, (job) => {
    if (job.status === 'COLLECTING') {
      const context = freshContext_();
      if (context.digest !== job.contextDigest) throw new Error('CONTEXT_CHANGED');
      const source = snapshotCsv_(job.sourceId, job.delimiter);
      if (source.version !== job.sourceVersion || source.digest !== job.sourceDigest) throw new Error('SOURCE_CHANGED');
      if (job.turnId !== turnId || job.outputs.length || job.pendingPath) throw new Error('PROVIDER_INVALID');
      job.contextFreshness = context.freshness; job.contextCheckedAt = context.checkedAt;
      job.findings = findings;
      job.status = 'PUBLISHING';
    } else if (job.status !== 'PUBLISHING' || job.pendingPath) throw new Error('CLAIM_LOST');
    if (job.bindingsDigest !== privateBindings_().digest || checkedFolder_() !== job.destination) {
      throw new Error('NOT_CONFIGURED');
    }
    job.pendingPath = output.name;
  });
  let file;
  try {
    const bound = loadJob_(jobId,principal);
    const destination = checkedFolder_();
    if (destination !== bound.destination || privateBindings_().digest !== bound.bindingsDigest) throw new Error('OUTPUT_UNKNOWN');
    const folder = DriveApp.getFolderById(destination);
    if (folder.getId() !== destination) throw new Error('OUTPUT_UNKNOWN');
    file = folder.createFile(Utilities.newBlob(output.bytes, output.mime, jobId + '-' + output.name));
    const id = file.getId();
    if (!validId_(id)) throw new Error('OUTPUT_UNKNOWN');
    const actual = DriveApp.getFileById(id);
    const parents = actual.getParents();
    let destinationFound = false;
    while (parents.hasNext()) { if (parents.next().getId() === destination) destinationFound = true; }
    const readback = actual.getBlob().getBytes();
    if (!destinationFound || actual.getMimeType() !== output.mime || readback.length !== output.bytes.length ||
        sha256_(readback) !== sha256_(output.bytes)) throw new Error('OUTPUT_UNKNOWN');
    const receipt = {name: output.name, id: id, sha256: sha256_(readback)};
    updateClaim_(jobId, principal, token, (job) => {
      if (job.status !== 'PUBLISHING' || job.pendingPath !== output.name) throw new Error('CLAIM_LOST');
      job.outputs.push(receipt); job.pendingPath = null;
    });
  } catch (_) { throw new Error('OUTPUT_UNKNOWN'); }
}
function savedOutputState_(status) { return status === 'OUTPUTS_SAVED' || status === 'COMPLETE'; }
function outputIntegrity_(job) {
  const expected = {'report.pdf':'application/pdf', 'chart.png':'image/png', 'draft.csv':'text/csv'};
  if (!savedOutputState_(job.status) || job.pendingPath || !Array.isArray(job.outputs) || job.outputs.length !== 3) {
    return {state: 'UNKNOWN'};
  }
  try {
    const names = new Set(), ids = new Set(), ordered = [];
    for (const saved of job.outputs) {
      if (!saved || !Object.prototype.hasOwnProperty.call(expected, saved.name) || names.has(saved.name) ||
          !validId_(saved.id) || ids.has(saved.id) || !/^[a-f0-9]{64}$/.test(saved.sha256 || '')) return {state: 'UNKNOWN'};
      names.add(saved.name); ids.add(saved.id);
      const file = DriveApp.getFileById(saved.id);
      if (!file || file.getId() !== saved.id) return {state: 'UNKNOWN'};
      if (job.bindingsDigest && (job.bindingsDigest !== privateBindings_().digest || job.destination !== checkedFolder_() ||
          file.getName() !== job.id + '-' + saved.name)) return {state:'CHANGED'};
      const bytes = file.getBlob().getBytes();
      const parents = file.getParents();
      let destinationFound = false, parentCount = 0;
      while (parents.hasNext()) { parentCount++; if (parents.next().getId() === privateBindings_().folder) destinationFound = true; }
      if (!destinationFound || parentCount !== 1 || file.getMimeType() !== expected[saved.name] ||
          !Array.isArray(bytes) || bytes.length > 2097152 || sha256_(bytes) !== saved.sha256) return {state: 'CHANGED'};
      ordered.push([saved.name, saved.id, saved.sha256]);
    }
    ordered.sort((a, b) => a[0].localeCompare(b[0]));
    return {state: 'OBSERVED_MATCH', digest: sha256_(stringBytes_(JSON.stringify([job.id, ordered])))};
  } catch (_) { return {state: 'UNKNOWN'}; }
}
function finishObservedPublication_(job) {
  if (job.pendingPath || !validId_(job.turnId) || !Array.isArray(job.outputs) || job.outputs.length !== 3 ||
      outputIntegrity_(Object.assign({},job,{status:'OUTPUTS_SAVED'})).state !== 'OBSERVED_MATCH') return false;
  markTerminal_(job,'OUTPUTS_SAVED','PARTIAL_ANSWER'); job.lease = null; return true;
}
function observedOutputState_(job, integrity) {
  const observation = job.outputObservation;
  if (!observation || integrity.state !== 'OBSERVED_MATCH') return {state: 'UNKNOWN'};
  const owner = properties_().getProperty('PP_OWNER_EMAIL'), now = Date.now();
  const pdf = job.outputs.find((item) => item.name === 'report.pdf');
  const png = job.outputs.find((item) => item.name === 'chart.png');
  if (!pdf || !png || observation.method !== 'OWNER_REPORTED_OPENED_AS_OF' || typeof owner !== 'string' ||
      observation.signer !== owner.toLowerCase() || observation.jobId !== job.id ||
      observation.pdfId !== pdf.id || observation.pngId !== png.id || observation.bindingDigest !== integrity.digest ||
      !Number.isSafeInteger(observation.checkedAt) || !Number.isSafeInteger(observation.expiresAt) ||
      observation.checkedAt > now || observation.expiresAt - observation.checkedAt !== 1800000) return {state: 'UNKNOWN'};
  if (observation.expiresAt <= now) return {state: 'EXPIRED'};
  return {state: 'OWNER_REPORTED_OPENED_AS_OF', checkedAt: new Date(observation.checkedAt).toISOString(),
    expiresAt: new Date(observation.expiresAt).toISOString()};
}
function resultWithIntegrity_(job) {
  const result = publicJob_(job);
  if (!savedOutputState_(job.status)) return result;
  const integrity = outputIntegrity_(job);
  result.integrity = integrity.state;
  result.outputObservation = observedOutputState_(job, integrity);
  return result;
}
function getOutputObservationSetup(id) {
  return publicly_(() => {
    const principal = owner_(authorize_());
    if (!validJobId_(id)) throw new Error('INVALID_REQUEST');
    return withLock_(() => {
      const props = properties_(), job = allJobs_(props).find((item) => item.id === id);
      if (!job || !savedOutputState_(job.status)) throw new Error('OUTPUT_OBSERVATION_UNAVAILABLE');
      const integrity = outputIntegrity_(job);
      if (integrity.state !== 'OBSERVED_MATCH') throw new Error('OUTPUT_OBSERVATION_UNAVAILABLE');
      const pdf = job.outputs.find((item) => item.name === 'report.pdf');
      const png = job.outputs.find((item) => item.name === 'chart.png');
      const now = Date.now(), ticket = Utilities.getUuid();
      putVerified_(props, 'PP_OUTPUT_OBSERVATION_TICKET', {ticket: ticket, signer: principal, jobId: id,
        pdfId: pdf.id, pngId: png.id, bindingDigest: integrity.digest, checkedAt: now, expiresAt: now + 300000});
      return {ticket: ticket, jobId: id, pdfId: pdf.id, pngId: png.id};
    });
  });
}
function recordOutputObservation(input) {
  return publicly_(() => {
    const principal = owner_(authorize_());
    if (!input || !validJobId_(input.jobId) || !validId_(input.pdfId) || !validId_(input.pngId) ||
        input.pdfOpened !== true || input.pngOpened !== true) throw new Error('INVALID_REQUEST');
    return withLock_(() => {
      const props = properties_(), job = allJobs_(props).find((item) => item.id === input.jobId);
      let ticket;
      try { ticket = JSON.parse(props.getProperty('PP_OUTPUT_OBSERVATION_TICKET') || 'null'); }
      catch (_) { throw new Error('OUTPUT_OBSERVATION_UNAVAILABLE'); }
      const now = Date.now();
      if (!job || !savedOutputState_(job.status) || !ticket || ticket.ticket !== input.ticket || ticket.signer !== principal ||
          ticket.jobId !== input.jobId || ticket.pdfId !== input.pdfId || ticket.pngId !== input.pngId ||
          !Number.isSafeInteger(ticket.checkedAt) || !Number.isSafeInteger(ticket.expiresAt) ||
          ticket.checkedAt > now || ticket.expiresAt <= now || ticket.expiresAt - ticket.checkedAt !== 300000) {
        throw new Error('OUTPUT_OBSERVATION_UNAVAILABLE');
      }
      const integrity = outputIntegrity_(job);
      if (integrity.state !== 'OBSERVED_MATCH' || integrity.digest !== ticket.bindingDigest) {
        throw new Error('OUTPUT_OBSERVATION_UNAVAILABLE');
      }
      job.outputObservation = {method: 'OWNER_REPORTED_OPENED_AS_OF', signer: principal, jobId: input.jobId,
        pdfId: input.pdfId, pngId: input.pngId, bindingDigest: integrity.digest, checkedAt: now, expiresAt: now + 1800000};
      saveJob_(job);
      props.deleteProperty('PP_OUTPUT_OBSERVATION_TICKET');
      return {state: 'OWNER_REPORTED_OPENED_AS_OF', checkedAt: new Date(now).toISOString(),
        expiresAt: new Date(now + 1800000).toISOString()};
    });
  });
}
function recoverableJob_(job) {
  if (job.bindingsDigest && !Number.isSafeInteger(job.messageIntentAt)) return false;
  if (job.pendingPath || !Array.isArray(job.outputs) || job.outputs.length) return false;
  if (job.status === 'COLLECTING') return !!job.lease && Number.isSafeInteger(job.lease.expiresAt) && job.lease.expiresAt <= Date.now();
  if (job.status === 'MESSAGE_INTENT') return Number.isSafeInteger(job.messageIntentAt) && Date.now() - job.messageIntentAt > 360000;
  return ['RUNNING', 'WAITING_CONTEXT', 'WAITING_SOURCE', 'WAITING_CONVERSION'].includes(job.status) ||
    (job.status === 'UNKNOWN' && ['CLAIM_STORAGE_UNCERTAIN','SUBMISSION_UNKNOWN', 'BALANCE_EXHAUSTED_SUBMISSION_UNKNOWN','SESSION_BUDGET_REACHED','SESSION_REQUIRES_ACTION','SESSION_STATE_UNKNOWN'].includes(job.reason));
}
function contextFailure_(job) {
  try {
    const pack = contextPack_().pack, doc = oracleMetadata_();
    if (sha256_(stringBytes_(curatedContextText_(pack))) !== job.contextDigest || doc.modifiedTime !== pack.oracleDoc.modifiedTime ||
        doc.version !== pack.oracleDoc.version) return 'CONTEXT_CHANGED';
    return 'CONTEXT_CONFIRMATION_REQUIRED';
  } catch (_) { return 'CONTEXT_UNAVAILABLE'; }
}
function finishClaim_(id, principal, token, error, completedTurnId, stoppedTurnId) {
  return withLock_(() => {
    const job = loadJob_(id, principal);
    if (!job.lease || job.lease.token !== token) return job;
    if (job.status === 'COLLECTING' && job.lease.expiresAt <= Date.now()) return job;
    if (job.status === 'PUBLISHING') {
      if (!finishObservedPublication_(job)) { job.status = 'UNKNOWN'; job.reason = 'PUBLICATION_UNCERTAIN'; }
    } else if (job.status === 'COLLECTING') {
      const code = error && error.message;
      const completed = validId_(completedTurnId) && job.turnId === completedTurnId &&
        !job.pendingPath && Array.isArray(job.outputs) && job.outputs.length === 0;
      if (code === 'CLAIM_STORAGE_UNCERTAIN') {
        if (validId_(stoppedTurnId) && job.turnId == null) job.turnId = stoppedTurnId;
        job.status = 'UNKNOWN'; job.reason = code;
      } else if (code === 'SESSION_FAILED') {
        markTerminal_(job,'STOPPED',code);
      } else if (['SESSION_BUDGET_REACHED','SESSION_REQUIRES_ACTION','SESSION_STATE_UNKNOWN'].includes(code)) {
        job.status = 'UNKNOWN'; job.reason = code;
      } else if (code === 'CONTEXT_STALE') {
        job.reason = contextFailure_(job);
        if (job.reason === 'CONTEXT_CHANGED' && completed) markTerminal_(job,'STOPPED',job.reason);
        else job.status = job.reason === 'CONTEXT_CHANGED' ? 'REVIEW_REQUIRED' : 'WAITING_CONTEXT';
      } else if (code === 'CONTEXT_CHANGED' || code === 'SOURCE_CHANGED') {
        if (completed) markTerminal_(job,'STOPPED',code);
        else { job.status = 'REVIEW_REQUIRED'; job.reason = code; }
      } else if (code === 'CONTEXT_UNAVAILABLE') {
        job.status = 'WAITING_CONTEXT'; job.reason = code;
      } else if (code === 'SOURCE_UNAVAILABLE') {
        job.status = 'WAITING_SOURCE'; job.reason = code;
      } else if (code === 'CONVERSION_UNAVAILABLE') {
        job.status = 'WAITING_CONVERSION'; job.reason = code;
      } else if (code === 'PROVIDER_UNKNOWN' || code === 'ACCOUNT_UNAVAILABLE') {
        job.status = 'UNKNOWN'; job.reason = 'SUBMISSION_UNKNOWN';
      } else if (code === 'PROVIDER_INVALID' && completed) {
        markTerminal_(job,'STOPPED','OUTPUT_VALIDATION_FAILED');
      } else {
        job.status = 'REVIEW_REQUIRED'; job.reason = 'VALIDATION_FAILED';
      }
      job.lease = null;
    }
    saveJob_(job); return job;
  });
}
function refreshJob_(job, principal) {
  const claim = claimCollection_(job.id, principal);
  if (!claim) return loadJob_(job.id, principal);
  job = claim.job;
  const token = claim.token;
  let completedTurnId = null, stoppedTurnId = null;
  try {
    const account = recoveryAccount_(job);
    const turn = observedRootOutcome_(account, job);
    if (!turn) return updateClaim_(job.id, principal, token, (current) => {
      if (current.status !== 'COLLECTING') throw new Error('CLAIM_LOST');
      current.status = claim.priorStatus === 'RUNNING' ? 'RUNNING' : 'UNKNOWN';
      current.reason = current.status === 'RUNNING' ? '' : 'SUBMISSION_UNKNOWN'; current.lease = null;
    });
    if (['failed','cancelled'].includes(turn.status)) stoppedTurnId = turn.id;
    const bound = updateClaim_(job.id, principal, token, (current) => {
      if (current.status !== 'COLLECTING' || (current.turnId != null && current.turnId !== turn.id)) throw new Error('PROVIDER_INVALID');
      current.turnId = turn.id;
      if (stoppedTurnId) {
        markTerminal_(current,'STOPPED','TURN_STOPPED'); current.lease = null;
      }
    });
    if (bound.status === 'STOPPED') return bound;
    completedTurnId = turn.id;
    const input = snapshotCsv_(job.sourceId, job.delimiter);
    if (input.version !== job.sourceVersion || input.digest !== job.sourceDigest) throw new Error('SOURCE_CHANGED');
    const context = freshContext_();
    if (context.digest !== job.contextDigest) throw new Error('CONTEXT_CHANGED');
    const validated = validateOutputs_(artifactBytes_(account, job.sessionId, turn.id), input, job.publicRecord);
    validated.files.forEach((output) => { publishFile_(job.id, principal, token, output, turn.id, validated.findings); });
    return updateClaim_(job.id, principal, token, (current) => {
      if (current.status !== 'PUBLISHING' || current.pendingPath || current.outputs.length !== 3) throw new Error('CLAIM_LOST');
      if (!finishObservedPublication_(current)) {
        current.status = 'UNKNOWN'; current.reason = 'PUBLICATION_UNCERTAIN'; current.lease = null;
      }
    });
  } catch (error) {
    return finishClaim_(job.id, principal, token, error, completedTurnId, stoppedTurnId);
  }
}
