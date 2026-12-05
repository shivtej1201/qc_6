/**
 * QC website checks: a Looker Studio Community Connector.
 *
 * Reads the site's data feed (Connections screen > "Looker Studio / Google Sheets feed" > Make a feed link) straight
 * into Looker Studio, with typed fields (dates, numbers, URLs) instead of an IMPORTDATA sheet in between.
 *
 * The feed link is the key: anyone with it can read the CSVs, so keep the data source's credentials private
 * (Looker Studio stores the link in the data source's config, visible to its editors). Replace or turn the link off
 * in QC any time. The feed holds addresses, numbers and problem titles; no page text.
 *
 * Deploy: see looker/README.md.
 */

var cc = DataStudioApp.createCommunityConnector();
var types = cc.FieldType;
var agg = cc.AggregationType;

/* The three feed files and their columns, in the order QC writes them (qc6/feed.py). */
var TABLES = {
  checks: [
    ['check', 'Check', types.NUMBER, 'dim'],
    ['date', 'Date', types.YEAR_MONTH_DAY, 'dim'],
    ['kind', 'Kind', types.TEXT, 'dim'],
    ['pages', 'Pages', types.NUMBER, 'sum'],
    ['ok_pages', 'OK pages', types.NUMBER, 'sum'],
    ['redirect_pages', 'Redirect pages', types.NUMBER, 'sum'],
    ['error_pages', 'Error pages', types.NUMBER, 'sum'],
    ['health_score', 'Health score', types.NUMBER, 'avg'],
    ['critical_found', 'Critical problems found', types.NUMBER, 'sum'],
    ['high_found', 'High problems found', types.NUMBER, 'sum'],
    ['medium_found', 'Medium problems found', types.NUMBER, 'sum'],
    ['low_found', 'Low problems found', types.NUMBER, 'sum']
  ],
  problems: [
    ['problem', 'Problem', types.TEXT, 'dim'],
    ['rule', 'Rule', types.TEXT, 'dim'],
    ['severity', 'Severity', types.TEXT, 'dim'],
    ['area', 'Area', types.TEXT, 'dim'],
    ['page_type', 'Page type', types.TEXT, 'dim'],
    ['pages_affected', 'Pages affected', types.NUMBER, 'sum'],
    ['status', 'Status', types.TEXT, 'dim'],
    ['owner', 'Owner', types.TEXT, 'dim'],
    ['since', 'Open since', types.YEAR_MONTH_DAY, 'dim'],
    ['regressed', 'Came back', types.BOOLEAN, 'dim'],
    ['example_url', 'Example page', types.URL, 'dim']
  ],
  segments: [
    ['segment', 'Segment', types.TEXT, 'dim'],
    ['pages', 'Pages', types.NUMBER, 'sum'],
    ['ok_pages', 'OK pages', types.NUMBER, 'sum'],
    ['redirect_pages', 'Redirect pages', types.NUMBER, 'sum'],
    ['error_pages', 'Error pages', types.NUMBER, 'sum'],
    ['noindex_pages', 'Noindex pages', types.NUMBER, 'sum'],
    ['pages_with_problems', 'Pages with problems', types.NUMBER, 'sum'],
    ['check', 'Check', types.NUMBER, 'dim']
  ]
};

var FEED_RE = /^(https?:\/\/[^\s?#]+\/api\/v2\/feed\/qcf_[A-Za-z0-9_\-]{8,76})\/(checks|problems|segments)\.csv$/;

function getAuthType() {
  return cc.newAuthTypeResponse().setAuthType(cc.AuthType.NONE).build();
}

function isAdminUser() {
  return false;
}

function getConfig(request) {
  var config = cc.getConfig();
  config.newInfo().setId('help')
    .setText('In QC open More tools > Connections, make a feed link for the site and paste any of its three links here.');
  config.newTextInput().setId('feed').setName('QC feed link')
    .setHelpText('Looks like https://qc.example.com/api/v2/feed/qcf_.../checks.csv')
    .setPlaceholder('https://.../api/v2/feed/qcf_.../checks.csv');
  config.newSelectSingle().setId('table').setName('Data')
    .addOption(config.newOptionBuilder().setLabel('Every check (the trend)').setValue('checks'))
    .addOption(config.newOptionBuilder().setLabel('Open problems now').setValue('problems'))
    .addOption(config.newOptionBuilder().setLabel('Pages per segment (latest check)').setValue('segments'));
  config.setDateRangeRequired(false);
  return config.build();
}

function configOf_(request) {
  var p = (request && request.configParams) || {};
  var link = String(p.feed || '').trim();
  var m = FEED_RE.exec(link);
  if (!m) {
    throwUser_('Paste a QC feed link: it ends in /checks.csv, /problems.csv or /segments.csv. Make one in QC under Connections.');
  }
  var table = TABLES[p.table] ? p.table : 'checks';
  return {base: m[1], table: table};
}

function fieldsFor_(table) {
  var fields = cc.getFields();
  TABLES[table].forEach(function (c) {
    var f = c[3] === 'dim' ? fields.newDimension() : fields.newMetric();
    f.setId(c[0]).setName(c[1]).setType(c[2]);
    if (c[3] === 'sum') f.setAggregation(agg.SUM);
    if (c[3] === 'avg') f.setAggregation(agg.AVG);
  });
  return fields;
}

function getSchema(request) {
  var c = configOf_(request);
  return {schema: fieldsFor_(c.table).build()};
}

function value_(raw, type) {
  if (raw === undefined || raw === null) return null;
  if (type === types.NUMBER) {
    if (raw === '') return null;
    var n = Number(raw);
    return isNaN(n) ? null : n;
  }
  if (type === types.YEAR_MONTH_DAY) return raw ? raw.replace(/-/g, '') : null;  // 2026-12-05 -> 20261205
  if (type === types.BOOLEAN) return raw === 'yes' || raw === 'true' || raw === '1';
  return raw;
}

function fetchCsv_(url) {
  var cache = CacheService.getScriptCache();
  var key = 'qc:' + Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, url));
  var hit = cache.get(key);
  if (hit) return Utilities.parseCsv(hit);
  var res = UrlFetchApp.fetch(url, {muteHttpExceptions: true, followRedirects: false,
                                    headers: {'Accept': 'text/csv'}});
  var code = res.getResponseCode();
  if (code === 404) throwUser_('QC says this feed link is not valid any more (it was replaced or turned off). Paste the new one.');
  if (code !== 200) throwUser_('QC answered ' + code + ' for the feed. Check that the QC address is reachable from Google.');
  var text = res.getContentText('UTF-8');
  if (text.length < 90000) cache.put(key, text, 600);   // 10 minutes; CacheService keeps up to 100 KB per entry
  return Utilities.parseCsv(text);
}

function getData(request) {
  var c = configOf_(request);
  var wanted = request.fields.map(function (f) { return f.name; });
  var fields = fieldsFor_(c.table).forIds(wanted);
  var rows = fetchCsv_(c.base + '/' + c.table + '.csv');
  if (!rows.length) return {schema: fields.build(), rows: []};
  var header = rows[0];
  var cols = TABLES[c.table];
  var pick = wanted.map(function (id) {
    var spec = cols.filter(function (x) { return x[0] === id; })[0];
    return {i: header.indexOf(id), type: spec ? spec[2] : types.TEXT};
  });
  var out = [];
  for (var r = 1; r < rows.length; r++) {
    var row = rows[r];
    if (row.length === 1 && row[0] === '') continue;
    out.push({values: pick.map(function (p) { return p.i < 0 ? null : value_(row[p.i], p.type); })});
  }
  return {schema: fields.build(), rows: out};
}

function throwUser_(text) {
  cc.newUserError().setText(text).setDebugText(text).throwException();
}
