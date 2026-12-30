// ページの読み込みの後に、ブラウザーが画面の位置を動かし終わるまで待つ。画面のテストで使う。
//
// ブラウザーは、読み込みが終わるときに、再読み込みの前の位置や URL の見出しの位置へ画面を動かす。
// その前にテストがスクロールすると、画面が戻され、スクロールの結果を確かめられない。
// 画面は load イベントより後の描画で動くこともあるため、描画も 2 回待つ。
// see: https://html.spec.whatwg.org/multipage/browsing-the-web.html#scroll-to-fragid
async function waitForScrollRestored(page) {
  await page.waitForFunction(() =>
    performance.getEntriesByType('navigation')[0].loadEventEnd > 0);
  await page.evaluate(() => new Promise(resolve =>
    requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

module.exports = {waitForScrollRestored};
