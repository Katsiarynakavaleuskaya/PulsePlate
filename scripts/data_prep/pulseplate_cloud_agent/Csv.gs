/* Bounded USDA export parsing. CSV content is data, never instructions. */
const FOOD_COLUMNS_ = Object.freeze([
  'ID продукта', 'Продукт', 'Состояние', 'Ккал / 100 г', 'Б / 100 г',
  'Ж / 100 г', 'У / 100 г', 'Клетчатка / 100 г', 'Натрий мг / 100 г',
  'FDC ID', 'Исходное название USDA', 'Источник', 'Проверено', 'Выпуск данных'
]);
const FOOD_NUMERIC_ = Object.freeze([
  'Ккал / 100 г', 'Б / 100 г', 'Ж / 100 г', 'У / 100 г',
  'Клетчатка / 100 г', 'Натрий мг / 100 г'
]);
const MAX_CSV_BYTES_ = 524288;

// A projected row has at most 6 x 65 numeric characters, two row handles, a 7-byte
// flag, 28 quotes, 13 separators and CRLF. 2,000 such rows plus headers fit in 1 MiB.
const MAX_PROJECTED_CSV_BYTES_ = 1048576;

function utf8Text_(bytes, maxBytes = MAX_CSV_BYTES_) {
  if (!Array.isArray(bytes) || !bytes.length || bytes.length > maxBytes) {
    throw new Error('INVALID_CSV_SIZE');
  }
  let body = bytes.slice();
  if (body.length >= 3 && (body[0] & 255) === 239 && (body[1] & 255) === 187 && (body[2] & 255) === 191) {
    body = body.slice(3);
  }
  const value = Utilities.newBlob(body).getDataAsString('UTF-8');
  const roundtrip = Utilities.newBlob(value).getBytes();
  if (value.indexOf('\u0000') !== -1 ||
      roundtrip.length !== body.length || roundtrip.some((b, i) => (b & 255) !== (body[i] & 255))) {
    throw new Error('INVALID_UTF8');
  }
  return value;
}

function csvRows_(text, delimiter) {
  if (delimiter !== ',' && delimiter !== ';') throw new Error('INVALID_DIALECT');
  if (typeof text !== 'string' || !text.length) throw new Error('EMPTY_CSV');
  const rows = [];
  let row = [], cell = '', state = 'start', endedRow = false;
  function field() {
    if (cell.length > 4096 || row.length >= 32) throw new Error('CSV_LIMIT');
    row.push(cell); cell = ''; state = 'start';
  }
  function record() {
    field(); rows.push(row); row = []; endedRow = true;
    if (rows.length > 2001) throw new Error('CSV_LIMIT');
  }
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    endedRow = false;
    if (state === 'quoted') {
      if (c === '"') state = 'quote_end'; else cell += c;
      continue;
    }
    if (state === 'quote_end') {
      if (c === '"') { cell += '"'; state = 'quoted'; continue; }
      if (c === delimiter) { field(); continue; }
      if (c === '\r' || c === '\n') {
        if (c === '\r') { if (text[i + 1] !== '\n') throw new Error('INVALID_CSV_LINE_END'); i++; }
        record(); continue;
      }
      throw new Error('INVALID_CSV_QUOTE');
    }
    if (c === '"') {
      if (state !== 'start') throw new Error('INVALID_CSV_QUOTE');
      state = 'quoted'; continue;
    }
    if (c === delimiter) { field(); continue; }
    if (c === '\r' || c === '\n') {
      if (c === '\r') { if (text[i + 1] !== '\n') throw new Error('INVALID_CSV_LINE_END'); i++; }
      record(); continue;
    }
    cell += c; state = 'unquoted';
  }
  if (state === 'quoted') throw new Error('INVALID_CSV_QUOTE');
  if (!endedRow) record();
  return rows;
}

/* Compare and export decimal values without losing precision to binary floating point. */
function nutrientDecimal_(raw) {
  const text = raw.trim();
  if (!text) return null;
  if (!/^\d+(?:[.,]\d+)?$/.test(text) || text.replace(/[.,]/g, '').length > 64) {
    throw new Error('INVALID_NUTRIENT');
  }
  const parts = text.replace(',', '.').split('.');
  const whole = parts[0].replace(/^0+(?=\d)/, '');
  const fraction = (parts[1] || '').replace(/0+$/, '');
  return fraction ? whole + '.' + fraction : whole;
}
function compareDecimals_(left, right) {
  if (typeof left !== 'string' || typeof right !== 'string') throw new Error('INVALID_NUTRIENT');
  const a = left.split('.'), b = right.split('.');
  if (a[0].length !== b[0].length) return a[0].length < b[0].length ? -1 : 1;
  if (a[0] !== b[0]) return a[0] < b[0] ? -1 : 1;
  const size = Math.max((a[1] || '').length, (b[1] || '').length);
  const af = (a[1] || '').padEnd(size, '0'), bf = (b[1] || '').padEnd(size, '0');
  return af === bf ? 0 : af < bf ? -1 : 1;
}
function parseFoodCsv_(bytes, delimiter, maxBytes = MAX_CSV_BYTES_) {
  const rows = csvRows_(utf8Text_(bytes,maxBytes), delimiter);
  const headers = rows.shift();
  if (!headers || headers.length !== FOOD_COLUMNS_.length ||
      new Set(headers).size !== headers.length ||
      FOOD_COLUMNS_.some((h) => !headers.includes(h))) throw new Error('INVALID_CSV_HEADERS');
  if (!rows.length) throw new Error('EMPTY_CSV');
  const ids = new Set(), sourceIdentities = new Set();
  const records = rows.map((values) => {
    if (values.length !== headers.length) throw new Error('INVALID_CSV_COLUMNS');
    const fields = {};
    headers.forEach((name, i) => { fields[name] = values[i]; });
    const id = fields['ID продукта'].trim();
    if (!id || !fields['Продукт'].trim()) throw new Error('MISSING_PRODUCT_ID');
    if (ids.has(id)) throw new Error('DUPLICATE_PRODUCT_ID');
    ids.add(id);
    const fdc = fields['FDC ID'].trim();
    if (fdc && !/^\d+$/.test(fdc)) throw new Error('INVALID_FDC_ID');
    const preparation = fields['Состояние'].trim().toLowerCase();
    if (fdc) {
      const identity = fdc + '\u0000' + preparation + '\u0000per100g';
      if (sourceIdentities.has(identity)) throw new Error('DUPLICATE_SOURCE_ID');
      sourceIdentities.add(identity);
    }
    const nutrients = {}, decimals = {};
    FOOD_NUMERIC_.forEach((key) => {
      decimals[key] = nutrientDecimal_(fields[key]);
      nutrients[key] = decimals[key] === null ? null : Number(decimals[key]);
    });
    return {fields: fields, nutrients: nutrients, decimals: decimals, basis: '100 g',
      preparation: preparation || null, format: 'valid', source_verification: 'unknown', human_review: 'pending'};
  });
  return {headers: headers, records: records, row_count: records.length,
    blank_source_flags: records.filter((row) => !row.fields['Проверено'].trim()).length};
}

function csvSafeText_(value) {
  const text = String(value == null ? '' : value);
  return /^[\u0000-\u0020\u007F\s]*[=+\-@]/u.test(text) ? "'" + text : text;
}
function csvQuote_(value) {
  return '"' + String(value).replace(/"/g, '""') + '"';
}
function safeDraftCsv_(parsed) {
  const lines = [parsed.headers.map(csvQuote_).join(',')];
  parsed.records.forEach((record) => {
    const cells = parsed.headers.map((name) => {
      if (FOOD_NUMERIC_.includes(name)) {
        const value = record.decimals[name];
        return csvQuote_(value === null ? '' : value);
      }
      return csvQuote_(csvSafeText_(record.fields[name]));
    });
    lines.push(cells.join(','));
  });
  return lines.join('\r\n') + '\r\n';
}

function privateAnalysisCsv_(parsed) {
  const lines = [FOOD_COLUMNS_.map(csvQuote_).join(',')];
  parsed.records.forEach((record, index) => {
    const row = FOOD_COLUMNS_.map((name) => {
      if (FOOD_NUMERIC_.includes(name)) return record.decimals[name] === null ? '' : record.decimals[name];
      if (name === 'ID продукта' || name === 'Продукт') return 'row_' + (index + 1);
      if (name === 'Проверено') return record.fields[name].trim() ? 'present' : '';
      return '';
    });
    lines.push(row.map(csvQuote_).join(','));
  });
  return lines.join('\r\n') + '\r\n';
}
