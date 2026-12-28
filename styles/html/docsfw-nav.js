/*!
 * Pandoc HTML の文書ツリー、ページ内目次、階層式ドロワーを制御する。
 * MkDocs Material と同じ 1400px / 76.234375em の境界を使用する。
 */
(function () {
  'use strict';

  var wideLayout = window.matchMedia('(min-width: 1400px)');
  var panelLayout = window.matchMedia('(max-width: 76.234375em)');
  var base = window.__DOCSFW_BASE__ == null ? '' : String(window.__DOCSFW_BASE__);
  var current = window.__DOCSFW_CURRENT__ == null ? '' : String(window.__DOCSFW_CURRENT__);
  var panels = {};
  var currentPanelKey = 'root';
  var activePanelKey = 'root';
  var panelSequence = 0;
  var branchSequence = 0;
  var navigation = null;
  var nodeKeys = new WeakMap();
  var currentNodes = new WeakSet();
  var expandedNodes = new WeakSet();
  var branchNodes = {};
  var selectHashTarget = null;
  var isJa = (document.documentElement.lang || 'ja').toLowerCase().indexOf('ja') === 0;

  function esc(value) {
    return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function href(url) { return base + url; }

  function chevron(direction) {
    var path = direction === 'back' ? 'M15.4 7.4 10.8 12l4.6 4.6L14 18l-6-6 6-6 1.4 1.4Z' :
      'm8.6 16.6 4.6-4.6-4.6-4.6L10 6l6 6-6 6-1.4-1.4Z';
    return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
  }

  function isAncestorOrEqual(node) {
    if (!current) { return false; }
    if (node.url && node.url === current) { return true; }
    var prefix = '';
    if (node.url && /\/index\.html$/.test(node.url)) { prefix = node.url.replace(/index\.html$/, ''); }
    else if (node.path) { prefix = node.path; }
    return !!prefix && current.indexOf(prefix) === 0;
  }

  function rowContent(node, currentId) {
    var title = esc(node.title || '(no title)');
    var selected = node.url && node.url === current;
    var cls = selected ? ' class="docsfw-current" aria-current="page"' : '';
    var id = selected && currentId ? ' id="docsfw-current-node"' : '';
    if (node.url) { return '<a' + id + ' href="' + esc(href(node.url)) + '"' + cls + '>' + title + '</a>'; }
    return '<span' + id + (selected ? ' class="docsfw-current"' : '') + '>' + title + '</span>';
  }

  function renderFlatNode(node) {
    var children = node.children || [];
    var expanded = expandedNodes.has(node);
    var ancestor = containsCurrent(node) && !(node.url && node.url === current);
    var branchId = 'docsfw-branch-' + (++branchSequence);
    if (children.length) { branchNodes[branchId] = node; }
    var html = '<li class="docsfw-nav-item' + (ancestor ? ' docsfw-nav-ancestor' : '') +
      '"><div class="docsfw-nav-row">' + rowContent(node, true);
    if (children.length) {
      html += '<button type="button" class="docsfw-nav-toggle" aria-controls="' + branchId +
        '" aria-expanded="' + expanded + '" aria-label="' + esc(node.title || '') +
        '">' + chevron('forward') + '</button>';
    }
    html += '</div>';
    if (children.length) {
      html += '<ul id="' + branchId + '" class="docsfw-nav-list"' + (expanded ? '' : ' hidden') + '>';
      if (expanded) {
        for (var i = 0; i < children.length; i++) { html += renderFlatNode(children[i]); }
      }
      html += '</ul>';
    }
    return html + '</li>';
  }

  function containsCurrent(node) { return currentNodes.has(node); }

  function indexCurrent(node) {
    var found = !!node.url && node.url === current;
    (node.children || []).forEach(function (child) {
      if (indexCurrent(child)) { found = true; }
    });
    if (found) { currentNodes.add(node); expandedNodes.add(node); }
    return found;
  }

  function revealCurrent() {
    if (!wideLayout.matches) { return; }
    var selected = document.querySelector('.docsfw-flat-nav .docsfw-current');
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    if (!selected || !sidebar) { return; }
    var rect = selected.getBoundingClientRect();
    var bounds = sidebar.getBoundingClientRect();
    if (rect.top < bounds.top + 33 || rect.bottom > bounds.bottom) {
      sidebar.scrollTop += rect.top - bounds.top - sidebar.clientHeight / 2;
    }
  }

  function allocatePanel(node, parentKey) {
    var key = 'panel-' + (++panelSequence);
    panels[key] = { key: key, node: node, parent: parentKey };
    nodeKeys.set(node, key);
    if (isAncestorOrEqual(node)) { currentPanelKey = key; }
    return key;
  }

  function registerPanels(nodes, parentKey) {
    for (var i = 0; i < nodes.length; i++) {
      var children = nodes[i].children || [];
      if (children.length) {
        var key = allocatePanel(nodes[i], parentKey);
        registerPanels(children, key);
      }
    }
  }

  function childPanelKey(node) { return nodeKeys.get(node) || ''; }

  function renderPanelRows(nodes, parentKey) {
    var html = '<ul class="docsfw-nav-list">';
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      var children = node.children || [];
      var target = children.length ? childPanelKey(node, parentKey) : '';
      html += '<li class="docsfw-nav-item"><div class="docsfw-nav-row">' + rowContent(node, false);
      if (target) {
        var label = isJa ? esc(node.title || '') + 'を開く' : 'Open ' + esc(node.title || '');
        html += '<button type="button" class="docsfw-nav-forward" data-panel-target="' + target +
          '" aria-label="' + label + '">' + chevron('forward') + '</button>';
      }
      html += '</div></li>';
    }
    return html + '</ul>';
  }

  function renderPanel(panel) {
    var root = panel.key === 'root';
    var classes = 'docsfw-nav-panel' + (panel.key === activePanelKey ? ' docsfw-panel-active' : '');
    var html = '<section class="' + classes + '" data-panel-key="' + panel.key + '"' +
      (panel.key === activePanelKey ? '' : ' hidden') + '>';
    if (!root) {
      var backLabel = isJa ? '前の階層へ戻る' : 'Back to previous level';
      var titleHtml = panel.node.url ?
        '<a class="docsfw-panel-title-text" href="' + esc(href(panel.node.url)) + '">' + esc(panel.node.title || '') + '</a>' :
        '<span class="docsfw-panel-title-text">' + esc(panel.node.title || '') + '</span>';
      html += '<div class="docsfw-panel-title"><button type="button" class="docsfw-nav-back" data-panel-target="' +
        esc(panel.parent) + '" aria-label="' + backLabel + '">' + chevron('back') + '</button>' + titleHtml + '</div>';
    }
    /* 見出しを除いた本体を 1 つの箱にまとめる。ドロワー幅が狭い段では、この箱だけを
       スクロールさせて、垂直スクロールバーが見出しへ掛からないようにする。 */
    html += '<div class="docsfw-panel-body">';
    if (root && panel.node.url) {
      html += '<div class="docsfw-panel-home docsfw-nav-row">' + rowContent(panel.node, false) + '</div>';
    }
    html += renderPanelRows(panel.node.children || [], panel.key);
    return html + '</div></section>';
  }

  function renderNavigation(nav) {
    var container = document.getElementById('docsfw-tree');
    if (!container || !nav) { return; }
    var home = document.getElementById('docsfw-home-container');
    if (home && nav.url) {
      var homeClass = nav.url === current ? ' class="docsfw-current" aria-current="page"' : '';
      var homeId = nav.url === current ? ' id="docsfw-current-node"' : '';
      home.innerHTML = '<div class="docsfw-home-link"><a' + homeId + ' href="' + esc(href(nav.url)) + '"' +
        homeClass + '>' + esc(nav.title || 'Home') + '</a></div>';
    }

    navigation = nav;
    currentNodes = new WeakSet(); expandedNodes = new WeakSet();
    nodeKeys = new WeakMap();
    indexCurrent(nav);
    panels = { root: { key: 'root', node: nav, parent: '' } };
    panelSequence = 0; currentPanelKey = 'root';
    registerPanels(nav.children || [], 'root');
    activePanelKey = currentPanelKey;
    renderVisibleNavigation();
    wirePanelButtons(container);
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    if (sidebar) { sidebar.classList.toggle('docsfw-child-panel-active', activePanelKey !== 'root'); }
  }

  function renderVisibleNavigation(direction) {
    var container = document.getElementById('docsfw-tree');
    if (!container || !navigation) { return; }
    // ページ内目次を、置き換える DOM の外へ退避する。
    var toc = document.getElementById('docsfw-page-toc');
    if (toc && container.contains(toc)) { container.parentNode.appendChild(toc); }
    branchSequence = 0; branchNodes = {};
    if (panelLayout.matches) {
      container.innerHTML = '<div class="docsfw-panel-nav">' + renderPanel(panels[activePanelKey]) + '</div>';
      var panel = container.querySelector('.docsfw-nav-panel');
      if (direction && panel) { panel.classList.add('docsfw-panel-enter-' + direction); }
    } else {
      var html = '<div class="docsfw-flat-nav"><ul class="docsfw-nav-list">';
      (navigation.children || []).forEach(function (node) { html += renderFlatNode(node); });
      container.innerHTML = html + '</ul></div>';
    }
    placePageToc();
  }

  function setActivePanel(key, direction, viaKeyboard) {
    if (!panels[key]) { return; }
    activePanelKey = key;
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    if (sidebar) { sidebar.classList.toggle('docsfw-child-panel-active', key !== 'root'); }
    if (panelLayout.matches) { renderVisibleNavigation(direction); }
    placePageToc();
    var heading = document.querySelector('.docsfw-nav-panel.docsfw-panel-active .docsfw-panel-title-text');
    if (heading && direction && viaKeyboard) { heading.setAttribute('tabindex', '-1'); heading.focus(); }
  }

  function wirePanelButtons(container) {
    if (container.__docsfwWired) { return; }
    container.__docsfwWired = true;
    container.addEventListener('click', function (event) {
      var toggle = event.target.closest ? event.target.closest('.docsfw-nav-toggle') : null;
      if (toggle) {
        var branch = document.getElementById(toggle.getAttribute('aria-controls'));
        var node = branchNodes[branch.id];
        if (branch.hidden) {
          expandedNodes.add(node);
          var html = '';
          (node.children || []).forEach(function (child) { html += renderFlatNode(child); });
          branch.innerHTML = html;
        } else {
          expandedNodes.delete(node);
          branch.querySelectorAll('ul[id]').forEach(function (list) { delete branchNodes[list.id]; });
          branch.replaceChildren();
        }
        branch.hidden = !branch.hidden;
        toggle.setAttribute('aria-expanded', String(!branch.hidden));
        return;
      }
      var button = event.target.closest ? event.target.closest('[data-panel-target]') : null;
      if (!button) { return; }
      setActivePanel(button.getAttribute('data-panel-target'),
        button.classList.contains('docsfw-nav-back') ? 'back' : 'forward', event.detail === 0);
    });
  }

  function placePageToc() {
    var pageToc = document.getElementById('docsfw-page-toc');
    var secondary = document.getElementById('TOC');
    if (!pageToc || !pageToc.querySelector('a[href^="#"]')) {
      if (pageToc) { pageToc.hidden = true; }
      if (secondary) { secondary.hidden = true; }
      return;
    }
    pageToc.hidden = false;
    pageToc.classList.remove('docsfw-combined-toc');
    if (wideLayout.matches && secondary) {
      var well = secondary.querySelector('.well');
      if (well) { well.appendChild(pageToc); }
      secondary.hidden = false;
      return;
    }
    if (secondary) { secondary.hidden = true; }
    pageToc.classList.add('docsfw-combined-toc');
    var target = panelLayout.matches ?
      document.querySelector('.docsfw-nav-panel.docsfw-panel-active .docsfw-panel-body') :
      document.querySelector('.docsfw-flat-nav');
    if (!target && panelLayout.matches) {
      target = document.querySelector('.docsfw-nav-panel.docsfw-panel-active');
    }
    if (!target) { target = document.querySelector('#docsfw-primary-sidebar > .well'); }
    if (target) { target.appendChild(pageToc); }
  }

  function normalizeTocLinks() {
    var toc = document.getElementById('docsfw-page-toc');
    if (!toc) { return; }
    if (!toc.querySelector('.docsfw-toc-title')) {
      var title = document.createElement('div');
      title.className = 'docsfw-toc-title';
      title.textContent = isJa ? '目次' : 'Table of contents';
      toc.insertBefore(title, toc.firstChild);
    }
    var links = toc.querySelectorAll('a');
    for (var i = 0; i < links.length; i++) { links[i].textContent = links[i].textContent; }
  }

  function initHeaderLinks() {
    var content = document.getElementById('docsfw-content');
    if (!content) { return; }
    var headings = content.querySelectorAll('h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]');
    for (var i = 0; i < headings.length; i++) {
      if (headings[i].querySelector('a.headerlink')) { continue; }
      var link = document.createElement('a');
      link.className = 'headerlink'; link.href = '#' + headings[i].id;
      link.title = 'Permanent link'; link.textContent = '\u00B6';
      headings[i].appendChild(link);
    }
  }

  function initTocTracking() {
    var toc = document.getElementById('docsfw-page-toc');
    var content = document.getElementById('docsfw-content');
    if (!toc || !content) { return; }
    var links = Array.prototype.slice.call(toc.querySelectorAll('a[href^="#"]'));
    var entries = links.map(function (link) {
      var hash = link.getAttribute('href').slice(1); var id;
      try { id = decodeURIComponent(hash); } catch (_error) { id = hash; }
      return { link: link, heading: document.getElementById(id) };
    }).filter(function (entry) { return !!entry.heading; });
    if (!entries.length) { return; }
    var anchorLine = parseFloat(getComputedStyle(document.documentElement)
      .getPropertyValue('--docsfw-anchor-line'));
    if (!isFinite(anchorLine)) { anchorLine = 88; }
    var scheduled = false;
    var activeIndex = -1;
    var hashSelectionTimer = null;
    var hashSelectionScrollHandler = null;
    function followActiveLink(link) {
      var scrollContainer;
      var visibleTop;
      if (wideLayout.matches) {
        scrollContainer = document.getElementById('TOC');
        if (!scrollContainer || !scrollContainer.contains(link)) { return; }
        var title = toc.querySelector('.docsfw-toc-title');
        visibleTop = scrollContainer.getBoundingClientRect().top +
          (title ? title.getBoundingClientRect().height : 0);
      } else {
        if (!document.body.classList.contains('docsfw-nav-open')) { return; }
        scrollContainer = link.closest(panelLayout.matches ?
          '.docsfw-panel-body' : '.docsfw-drawer-body');
        if (!scrollContainer) { return; }
        visibleTop = scrollContainer.getBoundingClientRect().top;
      }
      var bounds = scrollContainer.getBoundingClientRect();
      var linkBounds = link.getBoundingClientRect();
      var targetCenter = (visibleTop + bounds.bottom) / 2;
      var linkCenter = (linkBounds.top + linkBounds.bottom) / 2;
      scrollContainer.scrollTop += linkCenter - targetCenter;
    }
    function applySelection(selected, preserveSelected) {
      if (!preserveSelected &&
          window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1) {
        selected = entries.length - 1;
      }
      for (var j = 0; j < entries.length; j++) {
        entries[j].link.classList.toggle('docsfw-toc-passed', j <= selected);
        entries[j].link.classList.toggle('docsfw-toc-active', j === selected);
        if (j === selected) { entries[j].link.setAttribute('aria-current', 'location'); }
        else { entries[j].link.removeAttribute('aria-current'); }
      }
      if (selected >= 0 && selected !== activeIndex) { followActiveLink(entries[selected].link); }
      activeIndex = selected;
    }
    function update() {
      scheduled = false; var selected = -1;
      for (var i = 0; i < entries.length; i++) {
        if (entries[i].heading.getBoundingClientRect().top <= anchorLine) { selected = i; } else { break; }
      }
      applySelection(selected, false);
    }
    function hashIndex() {
      if (!window.location.hash) { return -1; }
      var hash = window.location.hash.slice(1); var id;
      try { id = decodeURIComponent(hash); } catch (_error) { id = hash; }
      for (var i = 0; i < entries.length; i++) {
        if (entries[i].heading.id === id) { return i; }
      }
      return -1;
    }
    /* 画面が、見出しへのアンカー移動で止まる位置にあるかを返す。
       文書の端に近い見出しは scroll-margin の位置まで動かせないため、端で止まっている場合も含める。
       see: https://developer.mozilla.org/en-US/docs/Web/CSS/scroll-margin-top */
    function isAtHashTarget(heading) {
      var margin = parseFloat(getComputedStyle(heading).scrollMarginTop) || 0;
      var offset = heading.getBoundingClientRect().top - margin;
      var atTop = window.scrollY <= 0;
      var atBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1;
      return Math.abs(offset) <= 2 || (atTop && offset < 0) || (atBottom && offset > 0);
    }
    function selectHashTarget() {
      var selected = hashIndex();
      if (selected < 0) { return; }
      if (hashSelectionTimer !== null) { window.clearTimeout(hashSelectionTimer); }
      if (hashSelectionScrollHandler) {
        window.removeEventListener('scroll', hashSelectionScrollHandler);
      }
      /* アンカー移動のスクロールが停止したあとで URL の見出しを反映する。
         停止するまでに別の位置へスクロールされた場合は、その位置の見出しを選ぶ。
         次の scroll が発生したときは通常の位置追従へ戻る。 */
      var settle = function () {
        if (hashSelectionTimer !== null) { window.clearTimeout(hashSelectionTimer); }
        if (hashSelectionScrollHandler) {
          window.removeEventListener('scroll', hashSelectionScrollHandler);
          hashSelectionScrollHandler = null;
        }
        if (hashIndex() !== selected) { return; }
        if (isAtHashTarget(entries[selected].heading)) { applySelection(selected, true); }
        else { update(); }
      };
      hashSelectionScrollHandler = function () {
        if (hashSelectionTimer !== null) { window.clearTimeout(hashSelectionTimer); }
        hashSelectionTimer = window.setTimeout(settle, 120);
      };
      window.addEventListener('scroll', hashSelectionScrollHandler, {passive: true});
      hashSelectionScrollHandler();
    }
    window.addEventListener('scroll', function () {
      if (!scheduled) { scheduled = true; window.requestAnimationFrame(update); }
    }, { passive: true });
    window.addEventListener('hashchange', selectHashTarget);
    window.addEventListener('pageshow', selectHashTarget);
    update(); selectHashTarget();
    return selectHashTarget;
  }

  function initBackToTop() {
    var button = document.getElementById('docsfw-top');
    if (!button) { return; }
    var label = isJa ? 'ページトップへ戻る' : 'Back to top';
    button.setAttribute('aria-label', label);
    var labelEl = document.getElementById('docsfw-top-label');
    if (labelEl) { labelEl.textContent = label; }

    var threshold = 400;
    var lastY = window.scrollY;
    var ticking = false;
    function update() {
      ticking = false;
      var y = window.scrollY;
      var scrollingUp = y < lastY;
      button.hidden = !(y > threshold && scrollingUp);
      lastY = y;
    }
    window.addEventListener('scroll', function () {
      if (!ticking) { ticking = true; window.requestAnimationFrame(update); }
    }, { passive: true });
    /* MkDocs Material は viewport のサイズ変化でも direction が上スクロール
       でなくなるため hidden になる。resize でも同様に消す。 */
    window.addEventListener('resize', function () {
      button.hidden = true;
      lastY = window.scrollY;
    }, { passive: true });

    button.addEventListener('click', function (event) {
      event.preventDefault();
      var reduceMotion = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
      var heading = document.querySelector('#docsfw-content h1');
      if (heading) {
        if (!heading.hasAttribute('tabindex')) { heading.setAttribute('tabindex', '-1'); }
        heading.focus({ preventScroll: true });
      }
      button.hidden = true;
    });
  }

  function closeDrawer(restoreFocus) {
    var button = document.getElementById('docsfw-hamburger');
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    document.body.classList.remove('docsfw-nav-open');
    if (button) { button.setAttribute('aria-expanded', 'false'); }
    if (sidebar) { sidebar.setAttribute('aria-hidden', wideLayout.matches ? 'false' : 'true'); }
    if (restoreFocus && button && !wideLayout.matches) { button.focus(); }
  }

  function openDrawer() {
    var button = document.getElementById('docsfw-hamburger');
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    document.dispatchEvent(new CustomEvent('docsfw:drawer-open'));
    document.body.classList.add('docsfw-nav-open');
    if (button) { button.setAttribute('aria-expanded', 'true'); }
    if (sidebar) { sidebar.setAttribute('aria-hidden', 'false'); }
    if (panelLayout.matches) { setActivePanel(currentPanelKey); }
    var selectionRoot = panelLayout.matches
      ? document.querySelector('.docsfw-nav-panel.docsfw-panel-active')
      : document;
    var selected = selectionRoot && selectionRoot.querySelector(
      '#docsfw-page-toc .docsfw-toc-active');
    if (!selected && selectionRoot) {
      selected = selectionRoot.querySelector(panelLayout.matches
        ? '.docsfw-current'
        : '.docsfw-flat-nav .docsfw-current');
    }
    if (selected) { selected.scrollIntoView({ block: 'center', behavior: 'auto' }); }
  }

  function initDrawer() {
    var button = document.getElementById('docsfw-hamburger');
    var backdrop = document.getElementById('docsfw-nav-backdrop');
    var sidebar = document.getElementById('docsfw-primary-sidebar');
    if (!button || !sidebar) { return; }
    button.setAttribute('aria-label', isJa ? 'ナビゲーション' : 'Navigation');
    sidebar.setAttribute('aria-label', isJa ? '文書ナビゲーション' : 'Document navigation');
    sidebar.setAttribute('aria-hidden', wideLayout.matches ? 'false' : 'true');
    button.addEventListener('click', function (event) {
      /* ポインター操作では MkDocs の label と同じくフォーカス表示を残さない。
         キーボードが生成する click は detail === 0 なのでフォーカスを維持する。
         MkDocs は開閉をフォーカスを受けない label と display: none の
         チェック ボックスで行うため、同じ規則を持つ実装を必要としない。 */
      var viaKeyboard = event.detail === 0;
      if (document.body.classList.contains('docsfw-nav-open')) { closeDrawer(viaKeyboard); }
      else { openDrawer(); }
      /* 開く向きでも必要。デスクトップのブラウザーはボタンのクリックで
         フォーカスを当てる。 */
      if (!viaKeyboard) { button.blur(); }
    });
    /* 狭い画面では覆いがヘッダーの上に重なり、ドロワー表示中はメニュー ボタンを
       押せない。指で閉じる経路はここだけのため、ポインター操作かどうかを見ないと
       毎回フォーカス枠が残る。 */
    if (backdrop) {
      backdrop.addEventListener('click', function (event) { closeDrawer(event.detail === 0); });
    }
    sidebar.addEventListener('click', function (event) {
      var link = event.target.closest ? event.target.closest('a[href]') : null;
      if (link) { closeDrawer(false); }
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && document.body.classList.contains('docsfw-nav-open')) { closeDrawer(true); }
    });
    document.addEventListener('docsfw:search-open', function () { closeDrawer(false); });
  }

  function loadNavigation(done) {
    if (!window.__DOCSFW_NAV_ENABLED__) { done(null); return; }
    if (window.__DOCSFW_NAV__) { done(window.__DOCSFW_NAV__); return; }
    var script = document.createElement('script'); script.src = base + 'nav-tree.js';
    script.onload = function () { done(window.__DOCSFW_NAV__ || null); };
    script.onerror = function () {
      var container = document.getElementById('docsfw-tree');
      if (container) { container.innerHTML = '<p class="docsfw-nav-unavailable">' +
        (isJa ? '文書一覧を読み込めませんでした。' : 'Document navigation is unavailable.') + '</p>'; }
      done(null);
    };
    document.head.appendChild(script);
  }

  function onLayoutChange() {
    closeDrawer(false);
    if (panelLayout.matches) { setActivePanel(currentPanelKey); }
    else { renderVisibleNavigation(); }
    placePageToc();
    revealCurrent();
  }

  function isReloadNavigation() {
    try {
      var entries = performance.getEntriesByType('navigation');
      if (entries.length) { return entries[0].type === 'reload'; }
      return !!performance.navigation && performance.navigation.type === 1;
    } catch (_error) {
      return false;
    }
  }

  function restoreHashPositionOnReload(selectHashTarget) {
    if (!window.location.hash || !isReloadNavigation()) { return; }
    /* Chrome は F5 で以前の絶対スクロール位置を復元する。図などが後から
       高さを持つページではフラグメントとの相対位置も維持されるため、
       pageshow 後に URL の対象へ着地し直す。 */
    function restore() {
      window.requestAnimationFrame(function () {
        var hash = window.location.hash.slice(1); var id;
        try { id = decodeURIComponent(hash); } catch (_error) { id = hash; }
        var target = document.getElementById(id);
        if (target) {
          target.scrollIntoView({ block: 'start', behavior: 'auto' });
          if (selectHashTarget) { selectHashTarget(); }
        }
      });
    }
    if (document.readyState === 'complete') { restore(); }
    else { window.addEventListener('pageshow', restore, { once: true }); }
  }

  function init() {
    initHeaderLinks(); normalizeTocLinks();
    selectHashTarget = initTocTracking();
    initDrawer(); initBackToTop(); placePageToc();
    restoreHashPositionOnReload(selectHashTarget);
    loadNavigation(function (nav) { if (nav) { renderNavigation(nav); } placePageToc(); revealCurrent(); });
    if (wideLayout.addEventListener) {
      wideLayout.addEventListener('change', onLayoutChange); panelLayout.addEventListener('change', onLayoutChange);
    } else {
      wideLayout.addListener(onLayoutChange); panelLayout.addListener(onLayoutChange);
    }
  }

  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', init); }
  else { init(); }
}());
