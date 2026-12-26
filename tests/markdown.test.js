const test = require("node:test"), assert = require("node:assert");
const M = require("../chat-ui/markdown.js");
const has = (html, ...parts) => parts.forEach((p) => assert.ok(html.includes(p), `missing ${p}\nin ${html}`));

test("highlighting does not corrupt its own tags", () => {
  const h = M.highlight('class A: x = "class 1"  # if 2', "python");
  assert.strictEqual(h, '<span class="tok-key">class</span> A: x = <span class="tok-str">&quot;class 1&quot;</span>  <span class="tok-com"># if 2</span>');
});
test("text of highlighted code is unchanged", () => {
  const src = 'if (a < 1 && b > "x\'") { return `t`; } // end\nlet u = "http://a/b";';
  const text = M.highlight(src, "js").replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
  assert.strictEqual(text, src);
});
test("model output cannot inject HTML or attributes", () => {
  for (const s of ['<img src=x onerror=alert(1)>', '[a](https://x"onmouseover="alert`1`)', 'https://x"onclick="y',
    '```"><script>x\ny\n```', '[a](javascript:alert(1))', '`<b>`', '| <i>a</i> | b |\n|--|--|\n| <u>c</u> | d |']) {
    const h = M.render(s);
    assert.ok(!/<(img|script|i|u|b)[\s>]/.test(h), h);
    assert.ok(!/<[^>]*\son\w+=/.test(h), h);
    assert.ok(!/href="javascript/i.test(h), h);
  }
});
test("list directly after a sentence", () => has(M.render("Steps:\n- one\n- two"), "<p>Steps:</p>", "<ul><li>one</li><li>two</li></ul>"));
test("numbered list with blank lines keeps counting", () => {
  const h = M.render("1. one\n\n2. two\n\n3. three");
  assert.strictEqual((h.match(/<ol/g) || []).length, 1);
  assert.strictEqual((h.match(/<li>/g) || []).length, 3);
});
test("nested list and code inside a list item", () => {
  has(M.render("1. a\n   - b\n2. c"), "<ol><li>a\n<ul><li>b</li></ul></li><li>c</li></ol>");
  has(M.render("1. run\n   ```sh\n   ls\n   ```\n2. done"), "<pre><code>ls</code></pre>", "<li>done</li>");
});
test("unclosed code fence renders while streaming", () => has(M.render("Hi\n```python\nx = 1"), "<p>Hi</p>", '<div class="codeblock">'));
test("formatting is not applied inside inline code", () => has(M.render("`a**b**c` and **d**"), "<code class=\"inline\">a**b**c</code>", "<strong>d</strong>"));
test("bold in headings, tables, quotes", () => {
  has(M.render("## A **b**"), "<h2>A <strong>b</strong></h2>");
  has(M.render("|a|b|\n|---|:-:|\n|1|**2**|"), "<th>a</th>", "<td><strong>2</strong></td>");
  has(M.render("> q\n> r"), "<blockquote><p>q<br>r</p></blockquote>");
});
test("multiplication is not italic", () => assert.strictEqual(M.render("2 * 3 * 4"), "<p>2 * 3 * 4</p>"));
test("link keeps trailing punctuation outside", () => has(M.render("See https://a.b/c."), 'href="https://a.b/c"', "</a>."));
test("thinking tags are split, also when unfinished", () => {
  assert.deepStrictEqual(M.splitThinking("<think>x</think>\nhi"), { think: "x", body: "hi" });
  assert.deepStrictEqual(M.splitThinking("<think>still"), { think: "still", body: "" });
});
test("odd input terminates", () => { for (const s of ["", "\n\n", "- ", "1.", "|", "#", "- a\n\n\n", "* * *", ">", "```", "\u00005\u0000", "- a\n- - -\n- b"]) M.render(s); });
