import { createContext, createElement, memo, useContext, useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components, type ExtraProps } from "react-markdown";
import remarkGfm from "remark-gfm";
import { openExternalUrl } from "../api/client";
import { CodeBlock } from "./conversation/CodeBlock";
import { PLACE, readFormula, withoutFormulas, type Formula, type MathNode } from "./conversation/math";
import { AppCard, ReferenceCard } from "./conversation/sandbox/AppCard";
import { InlinePicture } from "./conversation/sandbox/InlinePicture";
import { needsSandbox, readPicture } from "./conversation/sandbox/pictures";
import { drawingPage, readReference } from "./conversation/sandbox/policy";
import { FileLink, spotIn, type Spot } from "./side/spots";
import "../styles/conversation.css";

type Tree = { type: string; value?: string; tagName?: string; properties?: Record<string, unknown>; children?: Tree[]; position?: { start: { offset?: number }; end: { offset?: number } } };

/** Puts the formulas back where their places stand in the finished text. */
function putFormulas() {
  return (tree: Tree) => {
    const walk = (parent: Tree) => {
      parent.children = parent.children?.flatMap((child): Tree[] => {
        if (child.type !== "text" || !child.value?.includes("\uE000")) {
          walk(child);
          return [child];
        }
        const parts = child.value.split(PLACE);
        return parts.flatMap((part, index): Tree[] =>
          index % 2 ? [{ type: "element", tagName: "var", properties: { dataFormula: part }, children: [] }] : part ? [{ type: "text", value: part }] : [],
        );
      });
    };
    walk(tree);
  };
}

const set = (one: MathNode | string, key?: number): ReactNode =>
  typeof one === "string" ? one : createElement(one.tag, { ...one.attributes, className: one.attributes?.class, class: undefined, key }, ...one.children.map((child, index) => set(child, index)));

function FormulaView({ latex, isDisplay }: Formula) {
  const read = useMemo(() => {
    try {
      return readFormula(latex);
    } catch {
      return null;
    }
  }, [latex]);
  if (!read) return <code className={isDisplay ? "talk-formula is-raw" : undefined}>{latex}</code>;
  const math = createElement("math", { display: isDisplay ? "block" : "inline", "aria-label": latex }, set(read));
  return isDisplay ? <span className="talk-formula">{math}</span> : math;
}

const textOf = (node: Tree | undefined): string => node?.value ?? node?.children?.map(textOf).join("") ?? "";

function codeIn(pre: Tree | undefined): { language: string; code: string } {
  const code = pre?.children?.[0];
  const language = (code?.properties?.className as string[] | undefined)?.find((one) => one.startsWith("language-"))?.slice(9) ?? "";
  return { language, code: textOf(code).replace(/\n$/, "") };
}

/** More pages than this in one answer are only counted. */
const MOST_PREVIEWS = 6;

/** A page or a drawing is shown once the fence around it is closed. Until then it is code that is still being written. */
function isPreview(pre: Tree, source: string): boolean {
  const { language, code } = codeIn(pre);
  const kind = language.toLowerCase();
  if (kind !== "html-preview" && kind !== "svg" && !(kind === "mcp-app" && readReference(code))) return false;
  const lines = source.slice(pre.position?.start.offset, pre.position?.end.offset).trimEnd().split("\n");
  const fence = /[`~]{3,}/.exec(lines[0])?.[0] ?? "";
  const last = lines[lines.length - 1].replace(/^[\s>]*/, "");
  return lines.length > 1 && fence !== "" && last.startsWith(fence) && !last.replaceAll(fence[0], "");
}

/** Says what runs as a page of its own, and takes pictures out of the sentences around them. */
function arrangePreviews() {
  return (tree: Tree, file: { toString: () => string }) => {
    let count = 0;
    const mark = (node: Tree) => {
      count += 1;
      node.properties = { ...node.properties, dataShown: count <= MOST_PREVIEWS ? "yes" : "no" };
    };
    const walk = (parent: Tree, isPlain: boolean) => {
      parent.children = parent.children?.flatMap((child): Tree[] => {
        if (child.tagName === "pre" && isPreview(child, String(file))) mark(child);
        if (child.tagName === "img" && isPlain) return [{ type: "text", value: String(child.properties?.alt ?? "") }];
        if (child.tagName === "img" && needsSandbox(readPicture(String(child.properties?.src ?? "")))) mark(child);
        walk(child, isPlain || /^(table|a|h[1-6])$/.test(child.tagName ?? ""));
        return child.tagName === "p" ? apart(child) : [child];
      });
    };
    walk(tree, false);
    if (count > MOST_PREVIEWS) {
      const left = count - MOST_PREVIEWS;
      tree.children?.push({ type: "element", tagName: "small", properties: { className: ["talk-sandbox-more"] }, children: [{ type: "text", value: `${left} more ${left === 1 ? "preview" : "previews"} not shown` }] });
    }
  };
}

/** A paragraph with pictures in it becomes several. */
function apart(paragraph: Tree): Tree[] {
  const children = paragraph.children ?? [];
  if (!children.some((one) => one.tagName === "img")) return [paragraph];
  const parts: Tree[] = [];
  let words: Tree[] = [];
  const close = () => {
    if (words.some((one) => textOf(one).trim())) parts.push({ ...paragraph, children: words });
    words = [];
  };
  for (const child of children) {
    if (child.tagName !== "img") words.push(child);
    else {
      close();
      parts.push(child);
    }
  }
  close();
  return parts;
}

/** What the parts of an answer read. It is no part of `COMPONENTS`, so that a page stays while more words come. */
const AnswerContext = createContext<{ formulas: Formula[]; onOpenFile?: (path: string, line?: number) => void }>({ formulas: [] });

const file = (spot: Spot, children: ReactNode) => <FileLink spot={spot} className="talk-file">{children}</FileLink>;

const COMPONENTS: Components = {
  pre({ node }: ExtraProps) {
    const { language, code } = codeIn(node as unknown as Tree);
    if (node?.properties.dataShown !== "yes") return <CodeBlock language={language} code={code} />;
    const reference = language.toLowerCase() === "mcp-app" ? readReference(code) : null;
    return reference ? <ReferenceCard reference={reference} /> : <AppCard html={language.toLowerCase() === "svg" ? drawingPage(code) : code} />;
  },
  code({ children }) {
    const { onOpenFile } = useContext(AnswerContext);
    const spot = onOpenFile ? spotIn(String(children ?? "")) : null;
    return spot ? file(spot, <code>{children}</code>) : <code>{children}</code>;
  },
  a({ href, children }) {
    const { onOpenFile } = useContext(AnswerContext);
    const spot = href && !/^[a-z][a-z\d+.-]*:/i.test(href) && onOpenFile ? spotIn(decodeURI(href)) : null;
    if (spot) return file(spot, children);
    return <a href={href} onClick={(event) => { event.preventDefault(); if (href && /^(https?|mailto):/i.test(href)) void openExternalUrl(href).catch(() => {}); }}>{children}</a>;
  },
  img({ node, src, alt }) {
    return <InlinePicture source={String(src ?? "")} words={alt ?? ""} allowsDrawing={node?.properties.dataShown === "yes"} />;
  },
  ol({ start, children }) {
    return <ol style={{ counterReset: `talk ${(start ?? 1) - 1}` }}>{children}</ol>;
  },
  table({ children }) {
    return <div className="talk-table"><table>{children}</table></div>;
  },
  th({ children }) {
    return <th scope="col">{children}</th>;
  },
  li({ className, children }) {
    return <li className={className}><div>{children}</div></li>;
  },
  input({ checked }) {
    return <span className="talk-check" role="img" aria-label={checked ? "Done" : "Not done"}>{checked ? "☑" : "☐"}</span>;
  },
  var({ node }: ExtraProps) {
    const formula = useContext(AnswerContext).formulas[Number(node?.properties.dataFormula)];
    return formula ? <FormulaView {...formula} /> : null;
  },
};

/** What the model wrote: paragraphs, lists, headings, quotes, tables, code, formulas, pictures and pages. */
export const MarkdownContent = memo(function MarkdownContent({ content, onOpenFile }: {
  content: string;
  /** Without it the name of a file is no link. */
  onOpenFile?: (path: string, line?: number) => void;
}) {
  const { text, formulas } = useMemo(() => withoutFormulas(content), [content]);
  const answer = useMemo(() => ({ formulas, onOpenFile }), [formulas, onOpenFile]);
  return (
    <div className="talk-text">
      <AnswerContext value={answer}>
        <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[putFormulas, arrangePreviews]} components={COMPONENTS} urlTransform={(url) => url}>{text}</ReactMarkdown>
      </AnswerContext>
    </div>
  );
});
