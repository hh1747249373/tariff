/* 变化历史「按天小压缩包」流式落盘客户端（主站与三个子站共用）

   四站各自的 data/hpacks/day-YYYYMMDD.json.gz 是变化历史的小压缩包，
   清单 data/hpacks/manifest.json 列出近 30 天（轮更）与更早归档的所有小包。

   流程：
     1) 读清单 + 30 天轮更版本号台账 version-days.json，算出本地框架里
        还缺哪些小包；
     2) 用 DecompressionStream('gzip') 边下载边解压（流式），逐个通过
        Service Worker 的 apply-pack 落盘进 CacheStorage（本地框架）：
           · 包内容 → data/hpacks/day-<day>.json
           · 包内详情 → data/hist/<文件>.json
     3) 完全落盘后触发一次刷新页面；刷新前让 SW 重新缓存导航页，
        使关于页展示的版本号同步更新；
     4) 页面 loadHistory 改为调用 window.__tariffHistory.load()，从已落盘的
        小包合并出完整历史，不再一次性拉 13MB 明文 history.json。

   七天缺口补齐：
     本地展示的版本号（<html data-fw-hash>）若命中 version-days.json 台账
     近 7 天中的任意一天，说明本地框架只是「落后了几天」。此时把从那天到
     今天之间「空缺版本号」对应的四站历史小包一并流式下载落盘并更新展示，
     不做全量清缓存重建（那是极旧版本才需要的）。

   兼容：不支持 DecompressionStream 或无任何小包时，回落普通 history.json，
   绝不白屏；网络慢时不按累计时间判定失败，只认真实网络错误。
*/
(function () {
  'use strict';
  var SITE = location.pathname.replace(/\/index\.html$/, '/');
  if (SITE.slice(-1) !== '/') SITE += '/';
  /* 仓库根路径：主站 /tariff/，子站 /tariff/lt/ → /tariff/。
     版本台账与跨站小包都以仓库根为基准。 */
  var REPO_ROOT = SITE.replace(/\/(lt|dx|gd)\/$/, '/');
  var SUB = /\/(lt|dx|gd)\//.test(SITE);
  var HP = SITE + 'data/hpacks/';
  var VDAYS = SUB ? '../version-days.json' : 'version-days.json';
  /* 台账不带站点：四站共用一份 SW 缓存与一份已落盘清单，跨站补齐不重复下载 */
  var KEY = 'tariffHistPacks.v1';
  var GAP_KEY = 'tariffHistGap.v1';
  var BUSY = false;
  var state = { mode: '', missing: 0, applied: 0, failed: 0, complete: false, gap: false };

  /* 当前站点相对路径 */
  function siteAbs(p) {
    try { return new URL(p, location.origin + SITE).href; } catch (e) { return p; }
  }
  /* 仓库根相对路径（version-days.json 的 packs / 跨站小包） */
  function rootAbs(p) {
    try { return new URL(p, location.origin + REPO_ROOT).href; } catch (e) { return p; }
  }
  function getJson(url) {
    return fetch(url, { cache: 'no-store' }).then(function (r) {
      return r && r.ok ? r.json() : null;
    }).catch(function () { return null; });
  }
  function ledger() {
    try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; }
  }
  function saveLedger(l) {
    try { localStorage.setItem(KEY, JSON.stringify(l)); } catch (e) {}
  }

  /* ── 流式 gzip 解压 ── */
  function readGzip(resp, meta) {
    if (resp.headers && (resp.headers.get('content-encoding') || '').toLowerCase() === 'gzip') {
      return resp.text();
    }
    if (!window.DecompressionStream || !resp.body) {
      return Promise.reject(new Error('DecompressionStream unavailable'));
    }
    var total = Number((resp.headers && resp.headers.get('content-length')) || 0) || 0;
    var loaded = 0, src = resp.body;
    try {
      var counter = new TransformStream({
        transform: function (chunk, ctrl) {
          loaded += chunk.length;
          try {
            window.dispatchEvent(new CustomEvent('tariff-hist-pack-progress', {
              detail: { id: meta && meta.id, loaded: loaded, total: total }
            }));
          } catch (e) {}
          ctrl.enqueue(chunk);
        }
      });
      src = resp.body.pipeThrough(counter);
    } catch (e) { src = resp.body; }
    var stream = src.pipeThrough(new DecompressionStream('gzip'));
    var reader = stream.getReader(), chunks = [];
    function pump() {
      return reader.read().then(function (r) {
        if (r.done) {
          var size = 0, i, out, off = 0;
          for (i = 0; i < chunks.length; i++) size += chunks[i].length;
          out = new Uint8Array(size);
          for (i = 0; i < chunks.length; i++) { out.set(chunks[i], off); off += chunks[i].length; }
          return new TextDecoder('utf-8').decode(out);
        }
        chunks.push(r.value);
        return pump();
      });
    }
    return pump();
  }

  /* ── 落盘进本地框架缓存 ── */
  function applyFiles(files) {
    if (!('serviceWorker' in navigator)) return Promise.resolve(false);
    return navigator.serviceWorker.ready.then(function (reg) {
      var worker = reg.active || navigator.serviceWorker.controller;
      if (!worker) return false;
      return new Promise(function (resolve) {
        var ch = new MessageChannel(), done = false;
        var timer = setTimeout(function () { if (!done) { done = true; resolve(false); } }, 90000);
        ch.port1.onmessage = function (ev) {
          if (done) return;
          done = true; clearTimeout(timer);
          resolve(!!(ev.data && ev.data.ok));
        };
        worker.postMessage({ type: 'apply-pack', files: files }, [ch.port2]);
      });
    }).catch(function () { return false; });
  }

  function packUrl(item) {
    return (item._root ? rootAbs : siteAbs)(item.file);
  }
  function packCacheUrl(item) {
    var f = String(item.file || '');
    /* data/hpacks/day-20261213.json.gz → data/hpacks/day-20261213.json */
    return (item._root ? rootAbs : siteAbs)(f.replace(/\.gz$/, ''));
  }
  function detailBase(item) {
    if (!item._root) return SITE;
    var m = /^(lt|dx|gd)\//.exec(String(item.file || ''));
    return REPO_ROOT + (m ? m[1] + '/' : '');
  }

  /* ── 页面历史数据入口：从已落盘小包合并出原始 history 数组 ── */
  function readCachedPack(item) {
    return fetch(packCacheUrl(item), { cache: 'default' }).then(function (r) {
      return r && r.ok ? r.json() : null;
    }).catch(function () { return null; });
  }
  function load() {
    return getJson(HP + 'manifest.json?_fresh=1&_t=' + Date.now()).then(function (m) {
      if (!m || !Array.isArray(m.days)) return fallback();
      var list = (m.days || []).concat(m.archive || []);
      if (!list.length) return fallback();
      return Promise.all(list.map(readCachedPack)).then(function (packs) {
        var seen = Object.create(null), entries = [];
        packs.forEach(function (p) {
          if (!p || !Array.isArray(p.entries)) return;
          p.entries.forEach(function (e) {
            if (!e || !e.ts || seen[e.ts]) return;
            seen[e.ts] = 1;
            entries.push(e);
          });
        });
        if (!entries.length) return fallback();
        entries.sort(function (a, b) {
          var x = String(a.ts || ''), y = String(b.ts || '');
          return x < y ? -1 : (x > y ? 1 : 0);
        });
        state.mode = 'packs';
        return entries;
      });
    }).catch(function () { return fallback(); });
  }
  function fallback() {
    state.mode = 'fallback';
    return fetch(SITE + 'data/history.json', { cache: 'default' }).then(function (r) {
      return r && r.ok ? r.json() : [];
    }).catch(function () { return []; });
  }
  window.__tariffHistory = { load: load, state: state };

  /* ── 刷新：先让 SW 重新缓存导航页（更新关于页版本号展示），再整页刷新 ── */
  function refreshPage() {
    function afterCache() {
      /* 复用 update-client 的统一刷新去重逻辑，避免两个客户端各刷一次 */
      if (typeof window.__tariffReloadOnce === 'function') {
        window.__tariffReloadOnce(state.reloadVersion);
      } else {
        var u = location.href.split('#')[0]
          .replace(/([?&])_(t|fresh|hpacks|r)=[^&]*/g, '$1')
          .replace(/[?&]$/, '').replace(/\?&/g, '?');
        u += (u.indexOf('?') >= 0 ? '&' : '?') + '_hpacks=1&_t=' + Date.now();
        location.replace(u);
      }
    }
    if (!('serviceWorker' in navigator)) { afterCache(); return; }
    navigator.serviceWorker.ready.then(function (reg) {
      var w = reg.active || navigator.serviceWorker.controller;
      if (w) w.postMessage({ type: 'cache-page', url: location.href.split('#')[0] });
    }).catch(function () {});
    setTimeout(afterCache, 450);
  }

  /* ── 补包主流程 ── */
  function collectMissing(manifest, vdays, localHash) {
    var led = ledger();
    var need = [], seen = Object.create(null);
    function add(item) {
      var k = String(item.file || '');
      if (!k || seen[k]) return;
      seen[k] = 1;
      if (led[k] === item.hash) return;
      need.push(item);
    }
    /* 1) 当前站点清单里的全部小包（近 30 天 + 归档） */
    var own = (manifest.days || []).concat(manifest.archive || []);
    own.forEach(function (it) { add({ file: it.file, hash: it.hash, day: it.day }); });

    /* 2) 七天缺口：本地版本号命中台账近 7 天 → 补齐从那天到今天之间
          「空缺版本号」对应的四站历史小包 */
    var gap = false, idx = -1;
    var days = (vdays && Array.isArray(vdays.days)) ? vdays.days : [];
    if (localHash) {
      for (var i = 0; i < days.length; i++) {
        if (String(days[i].hash || '').toLowerCase() === localHash) { idx = i; break; }
      }
    }
    if (idx >= 0 && idx <= 6) {
      gap = true;
      for (var j = 0; j < idx; j++) {
        var packs = (days[j] && days[j].packs) || {};
        Object.keys(packs).forEach(function (s) {
          var p = packs[s];
          if (!p || !p.file) return;
          /* 台账里的 file 相对仓库根，标记 _root 走仓库根解析 */
          add({ file: p.file, hash: p.hash, day: days[j].day, _root: true,
                _url: rootAbs(p.file) });
        });
      }
    }
    return { need: need, gap: gap, idx: idx, days: days };
  }

  function run() {
    if (BUSY || !navigator.onLine || !('serviceWorker' in navigator)) return;
    var canStream = !!(window.DecompressionStream && window.ReadableStream && window.TextDecoder);
    if (!canStream) return;  /* 不支持流式解压 → 页面走普通 history.json */
    BUSY = true;
    var localHash = String(document.documentElement.getAttribute('data-fw-hash') || '').toLowerCase();
    Promise.all([
      getJson(HP + 'manifest.json?_fresh=1&_t=' + Date.now()),
      getJson(siteAbs(VDAYS) + '?_fresh=1&_t=' + Date.now())
    ]).then(function (rs) {
      var manifest = rs[0], vdays = rs[1];
      if (!manifest || !Array.isArray(manifest.days)) { BUSY = false; return; }
      var info = collectMissing(manifest, vdays, localHash);
      state.gap = info.gap;
      state.missing = info.need.length;
      if (!info.need.length) { BUSY = false; return; }
      var led = ledger(), applied = 0, failed = 0, first = false;
      /* 近 30 天小包优先（最新在前），归档包排后，保证最新历史先落盘 */
      info.need.sort(function (a, b) {
        return String(b.day || '').localeCompare(String(a.day || ''));
      });
      function next(i) {
        if (i >= info.need.length) return Promise.resolve();
        var item = info.need[i];
        var url = item._url || packUrl(item);
        /* 不按累计时间判定失败：慢网下允许长时间流式加载 */
        return fetch(url + (url.indexOf('?') < 0 ? '?' : '&') + '_t=' + Date.now(),
          { cache: 'no-store' }).then(function (resp) {
          if (!resp || !resp.ok) { failed++; return next(i + 1); }
          return readGzip(resp, { id: item.day }).then(function (text) {
            var pack = JSON.parse(text);
            if (!pack || !Array.isArray(pack.entries)) throw new Error('包内容异常');
            var files = [{
              url: packCacheUrl(item),
              body: JSON.stringify(pack)
            }];
            var det = pack.details || {}, base = detailBase(item);
            Object.keys(det).forEach(function (k) {
              files.push({
                url: new URL(k, location.origin + base).href,
                body: JSON.stringify(det[k])
              });
            });
            return applyFiles(files).then(function (ok) {
              if (!ok) { failed++; return next(i + 1); }
              led[item.file] = item.hash;
              saveLedger(led);
              applied++;
              if (!first) {
                first = true;
                try {
                  window.dispatchEvent(new CustomEvent('tariff-hist-pack-first', {
                    detail: { day: item.day, total: info.need.length }
                  }));
                } catch (e) {}
              }
              try {
                window.dispatchEvent(new CustomEvent('tariff-hist-pack-applied', {
                  detail: { day: item.day, done: applied, total: info.need.length }
                }));
              } catch (e) {}
              return next(i + 1);
            });
          }).catch(function () { failed++; return next(i + 1); });
        }).catch(function () { failed++; return next(i + 1); });
      }
      return next(0).then(function () {
        state.applied = applied; state.failed = failed;
        if (!applied) { BUSY = false; return; }
        state.complete = (failed === 0);
        state.reloadVersion = String(manifest.version || '') + ':' + applied + ':' + (info.gap ? 'gap' : 'full');
        try {
          window.dispatchEvent(new CustomEvent('tariff-hist-pack-complete', {
            detail: { version: state.reloadVersion, count: applied,
                      total: info.need.length, failed: failed, gap: info.gap, idx: info.idx }
          }));
        } catch (e) {}
        /* 完全落盘后触发刷新页面，刷新前已让 SW 重新缓存导航页以更新版本号展示 */
        refreshPage();
        BUSY = false;
      });
    }).catch(function () { BUSY = false; });
  }

  /* framework-guard 判定为「近七天版本缺口」时由它派发，走同一套补包逻辑 */
  window.addEventListener('tariff-hist-gap', function () { run(); });

  if (document.readyState === 'complete') run();
  else window.addEventListener('load', run);
  setInterval(function () {
    if (document.visibilityState === 'visible') run();
  }, 10 * 60 * 1000);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') run();
  });
})();
