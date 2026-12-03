import DOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/common'
import MarkdownIt from 'markdown-it'

const md = new MarkdownIt({
  html: false, // 模型输出里的 HTML 一律当文字显示
  linkify: true,
  breaks: true,
  highlight(code: string, lang: string): string {
    const body = lang && hljs.getLanguage(lang) ? hljs.highlight(code, { language: lang }).value : md.utils.escapeHtml(code)
    const label = md.utils.escapeHtml(lang || 'text')
    return `<pre class="code-block"><div class="code-head"><span>${label}</span><button type="button" data-copy>复制</button></div><code>${body}</code></pre>`
  },
})
// 不自动加载外部图片，避免模型输出借图片地址把内容带出去
md.renderer.rules.image = (tokens, i) => `[图片：${md.utils.escapeHtml(tokens[i].content)}]`

DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A') {
    node.setAttribute('target', '_blank')
    node.setAttribute('rel', 'noopener noreferrer')
  }
})

export const renderMarkdown = (text: string): string => DOMPurify.sanitize(md.render(text), { FORBID_TAGS: ['style', 'form', 'img'] })
