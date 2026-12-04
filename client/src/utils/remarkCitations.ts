/**
 * @file remarkCitations.ts
 * @description 把回答正文里的 `[1]` / `[12]` 转成可交互的链接节点。
 *
 * 为什么不直接对 Markdown 字符串做正则替换：正文里可能有代码块、行内代码，
 * 字符串替换会把 `code` 里的 `[1]` 也一起改掉。走 mdast 的 text 节点，
 * 只处理真正的正文，代码节点（`code` / `inlineCode`）天然被跳过。
 *
 * 产出的 link 节点用 `#ref-N` 作为 url，由 MessageBubble 的 `a` 渲染器
 * 识别并渲染成引用胶囊（弹层里显示对应来源）。
 */

interface MdNode {
  type: string;
  value?: string;
  url?: string;
  children?: MdNode[];
}

/** 只匹配独立的 `[数字]`，避免误伤 `[文字](url)` 这类链接。 */
const CITATION_RE = /^\[(\d{1,2})\]$/;

export function remarkCitations() {
  return (tree: MdNode) => {
    const walk = (node: MdNode) => {
      if (!node.children) return;

      const next: MdNode[] = [];
      for (const child of node.children) {
        if (child.type === 'text' && child.value) {
          // 按 `[数字]` 切分，保留分隔符本身
          for (const part of child.value.split(/(\[\d{1,2}\])/g)) {
            const match = CITATION_RE.exec(part);
            if (match) {
              next.push({
                type: 'link',
                url: `#ref-${match[1]}`,
                children: [{ type: 'text', value: part }],
              });
            } else if (part) {
              next.push({ type: 'text', value: part });
            }
          }
        } else {
          walk(child);
          next.push(child);
        }
      }
      node.children = next;
    };

    walk(tree);
  };
}
