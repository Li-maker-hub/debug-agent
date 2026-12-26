# Video / social media content lookup

## When to use
Questions about a video's title, description, channel/author, music/lyrics, or a post on a video/social platform.

## Steps
1. Search exact title + creator/channel and the requested attribute (description/简介, music, author, etc.). Search snippets often quote official descriptions verbatim.
2. If an official page or a verbatim quote of its description directly answers the question, treat that as evidence and answer; a second independent quote can confirm it. Do not chase the original platform page when the answer is already verbatim in snippets.
3. If the platform blocks automated access (403/412/captcha/login wall/empty JS), do not retry repeatedly. Use search snippets, mirrors/reposts, other media pages, or archived copies. After one failed fetch on a blocked domain, switch method rather than trying more mirrors blindly.
4. A distinctive sentence found in a snippet can be searched verbatim to surface other copies or the full description.
5. A fetch that returns only navigation/tags is a failed fetch; rely on snippets or another source.
6. Preserve exact official names and version qualifiers (language/dub/edition/original vs localized). Answer with the version the question/source names, minimally.
7. When the question says “according to the description/简介”, prefer the original description wording over commentary and preserve exact listed item names.

## Platform-specific fallbacks (generic, avoid blind retries)
8. **Weibo:** `weibo.com` often redirects to a visitor/login wall and `m.weibo.cn` may return 403. When a search result shows `www.sina.cn/media/<uid>` (profile mirror) or `www.sina.cn/news/detail/<id>.html` (post mirror), fetch that mirror instead. If you only have `weibo.com/u/<uid>` or the numeric UID, try `https://www.sina.cn/media/<uid>` directly. On a long profile mirror, pass `focus` with the distinctive post phrase/month (e.g. the ranking title) to pull that post; fetch the detail URL for the full caption. `web_fetch` lists `Image URLs` found on the page; if the ranking/answer is inside an attached screenshot, fetch that image URL and run `import ocr; print(ocr.ocr_image(...))` (try a crop around the central list), rather than guessing from the caption.
   - **Rolling-window check:** profile mirrors often contain only the latest ~100 posts. Check the `Date span in page` header (or inspect dates once). If the requested month/year lies outside that span and there is no pagination/load-more link, stop scanning that HTML; search the exact post/ranking title with month/year, detail-page IDs, or other mirrors instead.
9. **YouTube:** try the canonical tab URL directly (`https://www.youtube.com/@<handle>/videos`); for a channel's most-popular videos use the videos page with `?view=0&sort=p&flow=grid` or `?sort=p`. The saved HTML contains embedded `ytInitialData` JSON — parse it with `run_python` for `videoRenderer` titles, viewCountText and video IDs if the plain text preview omits ranking data. If direct YouTube fails, use public channel-stat mirrors found in search results only as leads, then verify. Direct YouTube pages and common stat mirrors can time out or return JS-only shells in the runner network; try at most one alternate mirror, then rely on search snippets that state explicit view counts rather than chaining more mirrors.
10. **Douyin / Bilibili / Xiaohongshu:** official pages may hide content in embedded JSON or meta tags; check the saved HTML for `__INITIAL_STATE__`, `_ROUTER_DATA`, `description`/`og:description`, and author fields. If a profile or post screenshot carries the fact (certification, location, caption), download it and OCR it. If `web_fetch` reports an identical short/JS-shell HTML already seen on this domain (or several video pages have the same tiny visible text/size), stop fetching more pages there: rely on search snippets, one share/profile endpoint at most, or a third-party article.
11. **Post lists / monthly rankings:** confirm the post's date/month matches the question before extracting names. Search the exact caption phrase plus month/year to surface the specific detail page or a repost with readable text.
12. **Highest likes / highest views / ranking evidence:** do not infer “the most-liked answer” from a profile certification or “the most-viewed video” from the channel's overall topic. Require a snippet or page that ties the same account/channel + the specific post/video + an explicit vote/view/rank value or order. If only profile-level or indirect-article evidence exists after one targeted query, report 无法确定 instead of guessing a field from it.

## Completion condition
The requested fact is directly stated in the official content or a verbatim source and matches the requested language/version.

## Exit condition
Answer once the supporting snippet/fetch is found. If sources remain blocked or conflicting after varied queries/providers, use the best-supported evidence or report the source-unavailable state honestly.