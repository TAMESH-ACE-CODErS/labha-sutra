/**
 * Labha Sutra - Google Sheets glue (Apps Script)
 * - Color codes rows by status_color
 * - Pushes Human Lock / status changes to FastAPI webhook-style endpoint
 *
 * Setup:
 * 1) Extensions -> Apps Script -> paste this file
 * 2) Set LABHA_API_BASE and LABHA_API_KEY
 * 3) Add columns: lead_uid, status_color, human_lock, notes
 */
const LABHA_API_BASE = 'http://YOUR_SERVER:8000';
const LABHA_API_KEY = 'labha-admin-dev-key';

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('Labha Sutra')
    .addItem('Sync colors', 'syncColors')
    .addItem('Push selected row lock', 'pushSelectedLock')
    .addToUi();
}

function onEdit(e) {
  try {
    if (!e || !e.range) return;
    const sheet = e.range.getSheet();
    const headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
    const colName = String(headers[e.range.getColumn() - 1] || '').trim().toLowerCase();
    if (['status_color', 'human_lock', 'notes'].indexOf(colName) === -1) return;

    const row = e.range.getRow();
    if (row <= 1) return;
    const rowValues = sheet.getRange(row, 1, 1, sheet.getLastColumn()).getValues()[0];
    const record = {};
    headers.forEach((h, i) => record[String(h).trim()] = rowValues[i]);

    const leadUid = record['lead_uid'] || record['Lead UID'] || record['leadUid'];
    if (!leadUid) return;

    const status = String(record['status_color'] || 'NONE').toUpperCase();
    const humanLock = String(record['human_lock']).toLowerCase() === 'true' || record['human_lock'] === true;
    pushLock(String(leadUid), humanLock, status, String(record['notes'] || ''));
    colorRow(sheet, row, status);
  } catch (err) {
    console.log('Labha Sutra onEdit error: ' + err);
  }
}

function pushLock(leadUid, humanLock, statusColor, note) {
  const url = LABHA_API_BASE.replace(/\/$/, '') + '/leads/' + encodeURIComponent(leadUid) + '/lock';
  const payload = { human_lock: humanLock, status_color: statusColor, note: note };
  const options = {
    method: 'patch',
    contentType: 'application/json',
    headers: { 'X-API-Key': LABHA_API_KEY },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  };
  const res = UrlFetchApp.fetch(url, options);
  return res.getContentText();
}

function syncColors() {
  const sheet = SpreadsheetApp.getActiveSheet();
  const values = sheet.getDataRange().getValues();
  if (values.length < 2) return;
  const headers = values[0].map(h => String(h).trim().toLowerCase());
  const statusIdx = headers.indexOf('status_color');
  if (statusIdx === -1) return;
  for (let i = 1; i < values.length; i++) {
    colorRow(sheet, i + 1, String(values[i][statusIdx] || 'NONE').toUpperCase());
  }
}

function colorRow(sheet, row, status) {
  const lastCol = sheet.getLastColumn();
  const range = sheet.getRange(row, 1, 1, lastCol);
  let color = '#ffffff';
  if (status === 'RED') color = '#f4cccc';
  if (status === 'YELLOW') color = '#fff2cc';
  if (status === 'GREEN') color = '#d9ead3';
  range.setBackground(color);
}

function pushSelectedLock() {
  const sheet = SpreadsheetApp.getActiveSheet();
  const row = sheet.getActiveRange().getRow();
  if (row <= 1) return;
  const headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0].map(h => String(h).trim());
  const rowValues = sheet.getRange(row, 1, 1, sheet.getLastColumn()).getValues()[0];
  const record = {};
  headers.forEach((h, i) => record[h] = rowValues[i]);
  const leadUid = record['lead_uid'];
  if (!leadUid) { SpreadsheetApp.getUi().alert('No lead_uid found in this row.'); return; }
  const status = String(record['status_color'] || 'NONE').toUpperCase();
  const humanLock = String(record['human_lock']).toLowerCase() === 'true' || record['human_lock'] === true;
  const resp = pushLock(String(leadUid), humanLock, status, String(record['notes'] || ''));
  SpreadsheetApp.getUi().alert('Labha Sutra: ' + resp);
}
