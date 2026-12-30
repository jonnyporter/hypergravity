/** Formulas in what an agent wrote. They leave the text before Markdown reads it, because that would take their backslashes. */
export interface Formula {
  latex: string;
  isDisplay: boolean;
}

const OPENS = "\uE000";
const CLOSES = "\uE001";
export const PLACE = /\uE000(\d+)\uE001/g;

/** Code stays what it is, and so does money: "$5 to $10" is no formula. */
const PARTS =
  /(^|\n)[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n[ \t]*\2[^\n]*(?=\n|$)|$)|(`+)(?!`)[\s\S]*?[^`]\3(?!`)|\\\\(?![[(])|\\\$|\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\w$])\$(?![\s$\d.,])((?:\\.|[^$\n\\])*?[^\s$([{"“‘–\u2014\\])\$(?![\d$])|(?<![\w$])\$(\d+(?:\.\d+)?\s*(?:[=<>+*/^\\]|[a-z]\b)(?:\\.|[^$\n\\])*?[^\s$([{"“‘–\u2014\\])\$(?![\d$\w])/g;

export function withoutFormulas(text: string): { text: string; formulas: Formula[] } {
  const formulas: Formula[] = [];
  if (!/[$]|\\[([]/.test(text)) return { text, formulas };
  const put = (latex: string, isDisplay: boolean) => `${OPENS}${formulas.push({ latex: latex.trim(), isDisplay }) - 1}${CLOSES}`;
  return {
    formulas,
    text: text.replace(PARTS, (whole, _start, _fence, _ticks, dollars, brackets, round, single, number) => {
      if (dollars ?? brackets) return put(dollars ?? brackets, true);
      const inline = round ?? single ?? number;
      return inline ? put(inline, false) : whole;
    }),
  };
}

// From LaTeX to MathML, which the browser sets by itself

export type MathNode = { tag: string; attributes?: Record<string, string>; children: Array<MathNode | string> };

const GREEK = "alpha α beta β gamma γ delta δ epsilon ε varepsilon ε zeta ζ eta η theta θ vartheta ϑ iota ι kappa κ lambda λ mu μ nu ν xi ξ pi π varpi ϖ rho ρ sigma σ varsigma ς tau τ upsilon υ phi φ varphi φ chi χ psi ψ omega ω Gamma Γ Delta Δ Theta Θ Lambda Λ Xi Ξ Pi Π Sigma Σ Upsilon Υ Phi Φ Psi Ψ Omega Ω infty ∞ partial ∂ nabla ∇ hbar ℏ ell ℓ Re ℜ Im ℑ aleph ℵ emptyset ∅ varnothing ∅ angle ∠ top ⊤ bot ⊥";
const SIGNS =
  "times × cdot ⋅ div ÷ pm ± mp ∓ ast ∗ star ⋆ circ ∘ bullet ∙ leq ≤ le ≤ geq ≥ ge ≥ neq ≠ ne ≠ approx ≈ equiv ≡ sim ∼ simeq ≃ cong ≅ propto ∝ ll ≪ gg ≫ in ∈ notin ∉ ni ∋ subset ⊂ supset ⊃ subseteq ⊆ supseteq ⊇ cup ∪ cap ∩ setminus ∖ forall ∀ exists ∃ nexists ∄ neg ¬ lnot ¬ land ∧ wedge ∧ lor ∨ vee ∨ oplus ⊕ otimes ⊗ perp ⟂ parallel ∥ mid ∣ to → rightarrow → leftarrow ← leftrightarrow ↔ Rightarrow ⇒ implies ⇒ Leftarrow ⇐ Leftrightarrow ⇔ iff ⇔ mapsto ↦ uparrow ↑ downarrow ↓ ldots … dots … cdots ⋯ vdots ⋮ ddots ⋱ prime ′ langle ⟨ rangle ⟩ lfloor ⌊ rfloor ⌋ lceil ⌈ rceil ⌉ vert | Vert ‖ lbrace { rbrace } colon :";
const LARGE = "sum ∑ prod ∏ coprod ∐ int ∫ iint ∬ iiint ∭ oint ∮ bigcup ⋃ bigcap ⋂ bigoplus ⨁ bigotimes ⨂";
const ACCENTS = "hat ^ widehat ^ bar ¯ overline ¯ vec → tilde ~ widetilde ~ dot ˙ ddot ¨ overbrace ⏞";
const FUNCTIONS = new Set("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh log ln lg exp lim limsup liminf max min sup inf det dim ker deg gcd arg Pr mod".split(" "));
const FACES: Record<string, string> = { mathbb: "double-struck", mathcal: "script", mathscr: "script", mathfrak: "fraktur", mathbf: "bold", boldsymbol: "bold-italic", mathrm: "normal", operatorname: "normal", mathsf: "sans-serif", mathtt: "monospace", mathit: "italic" };
const SPACES: Record<string, string> = { ",": "0.167em", ":": "0.222em", ">": "0.222em", ";": "0.278em", "!": "-0.167em", quad: "1em", qquad: "2em", " ": "0.25em" };
const FENCES: Record<string, [string, string]> = { pmatrix: ["(", ")"], bmatrix: ["[", "]"], Bmatrix: ["{", "}"], vmatrix: ["|", "|"], Vmatrix: ["‖", "‖"], cases: ["{", ""] };

const table = (words: string) => {
  const parts = words.split(" ");
  return new Map(parts.flatMap((word, index) => (index % 2 ? [] : [[word, parts[index + 1]] as const])));
};
const letters = table(GREEK), signs = table(SIGNS), large = table(LARGE), accents = table(ACCENTS);

const node = (tag: string, children: Array<MathNode | string>, attributes?: Record<string, string>): MathNode => ({ tag, children, attributes });
const row = (children: MathNode[]): MathNode => (children.length === 1 ? children[0] : node("mrow", children));
const sign = (text: string, attributes?: Record<string, string>) => node("mo", [text], attributes);

const FACE_STARTS: Record<string, [number, number, number]> = {
  "double-struck": [0x1d538, 0x1d552, 0x1d7d8], bold: [0x1d400, 0x1d41a, 0x1d7ce], "bold-italic": [0x1d468, 0x1d482, 0x1d7ce], script: [0x1d49c, 0x1d4b6, 0], fraktur: [0x1d504, 0x1d51e, 0],
  "sans-serif": [0x1d5a0, 0x1d5ba, 0x1d7e2], monospace: [0x1d670, 0x1d68a, 0x1d7f6],
};
const HOLES: Record<string, string> = {
  "double-struckC": "ℂ", "double-struckH": "ℍ", "double-struckN": "ℕ", "double-struckP": "ℙ", "double-struckQ": "ℚ", "double-struckR": "ℝ", "double-struckZ": "ℤ",
  scriptB: "ℬ", scriptE: "ℰ", scriptF: "ℱ", scriptH: "ℋ", scriptI: "ℐ", scriptL: "ℒ", scriptM: "ℳ", scriptR: "ℛ", scripte: "ℯ", scriptg: "ℊ", scripto: "ℴ",
  frakturC: "ℭ", frakturH: "ℌ", frakturI: "ℑ", frakturR: "ℜ", frakturZ: "ℨ",
};
function faced(text: string, face: string): string {
  const starts = FACE_STARTS[face];
  if (!starts) return text;
  return [...text].map((one) => {
    if (HOLES[face + one]) return HOLES[face + one];
    const at = /[A-Z]/.test(one) ? starts[0] + one.charCodeAt(0) - 65 : /[a-z]/.test(one) ? starts[1] + one.charCodeAt(0) - 97 : /\d/.test(one) && starts[2] ? starts[2] + Number(one) : 0;
    return at ? String.fromCodePoint(at) : one;
  }).join("");
}

/** What cannot be read throws, and is shown as it was written. */
export function readFormula(latex: string): MathNode {
  const tokens = latex.match(/\\[a-zA-Z]+\*?|\\[\s\S]|[\s\S]/gu) ?? [];
  let at = 0;
  const skip = () => { while (/^\s$/.test(tokens[at] ?? "")) at += 1; };
  const words = (): string => {
    skip();
    if (tokens[at] !== "{") return tokens[at++] ?? "";
    let depth = 0, said = "";
    do {
      const token = tokens[at++];
      if (token === undefined) throw new Error("open group");
      if (token === "{" && depth++ === 0) continue;
      if (token === "}" && --depth === 0) break;
      said += token;
    } while (depth > 0);
    return said;
  };
  const one = (): MathNode => {
    skip();
    const found = atom();
    if (!found) throw new Error("nothing there");
    return found;
  };
  const fence = (): string => {
    skip();
    const token = tokens[at++] ?? "";
    return token === "." ? "" : token.startsWith("\\") ? (signs.get(token.slice(1)) ?? token.slice(1)) : token;
  };
  const cells = (end: () => boolean): MathNode[] => {
    const rows: MathNode[][] = [[]];
    for (;;) {
      rows.at(-1)!.push(node("mtd", list(() => tokens[at] === "&" || tokens[at] === "\\\\" || end())));
      if (tokens[at] === "&") at += 1;
      else if (tokens[at] === "\\\\") { at += 1; skip(); if (!end()) rows.push([]); else break; } else break;
    }
    return rows.map((cellsOfRow) => node("mtr", cellsOfRow));
  };
  const atom = (): MathNode | null => {
    const token = tokens[at++];
    if (token === undefined) return null;
    if (token === "{") {
      const inside = list(() => tokens[at] === "}");
      if (tokens[at++] !== "}") throw new Error("open group");
      return row(inside.length ? inside : [node("mrow", [])]);
    }
    if (/^\d$/.test(token)) {
      let number = token;
      while (/^[\d.,]$/.test(tokens[at] ?? "") && (/\d/.test(tokens[at]) || /\d/.test(tokens[at + 1] ?? ""))) number += tokens[at++];
      return node("mn", [number]);
    }
    if (/^\p{L}$/u.test(token)) return node("mi", [token]);
    if (!token.startsWith("\\")) return sign(token === "-" ? "−" : token === "*" ? "∗" : token === "'" ? "′" : token === "~" ? "\u00a0" : token);
    const name = token.slice(1);
    if (letters.has(name)) return node("mi", [letters.get(name)!], /^[A-Z]/.test(name) ? { mathvariant: "normal" } : undefined);
    if (signs.has(name)) return sign(signs.get(name)!);
    if (large.has(name)) return sign(large.get(name)!, { largeop: "true", movablelimits: name.endsWith("int") ? "false" : "true" });
    if (accents.has(name)) return node("mover", [one(), sign(accents.get(name)!, { stretchy: String(/wide|line|brace/.test(name)) })], { accent: "true" });
    if (FUNCTIONS.has(name)) return node("mi", [name], { mathvariant: "normal" });
    if (SPACES[name]) return node("mspace", [], { width: SPACES[name] });
    if (/^[dt]?frac$/.test(name)) return node("mfrac", [one(), one()]);
    if (/^[dt]?binom$/.test(name)) return node("mrow", [sign("("), node("mfrac", [one(), one()], { linethickness: "0" }), sign(")")]);
    if (name === "sqrt") {
      skip();
      if (tokens[at] !== "[") return node("msqrt", [one()]);
      at += 1;
      const degree = row(list(() => tokens[at] === "]"));
      at += 1;
      return node("mroot", [one(), degree]);
    }
    if (/^(text|textbf|textit|textrm|mbox)$/.test(name)) return node("mtext", [words().replace(/^ | $/g, "\u00a0")]);
    if (name === "underline" || name === "underbrace") return node("munder", [one(), sign(name === "underline" ? "_" : "⏟", { stretchy: "true" })]);
    if (FACES[name.replace("*", "")]) {
      const face = FACES[name.replace("*", "")];
      const said = words();
      return /[\\{^_]/.test(said) ? readFormula(said) : node("mi", [faced(said, face)], { mathvariant: "normal" });
    }
    if (name === "left") {
      const opens = fence();
      const inside = list(() => tokens[at] === "\\right");
      if (tokens[at++] !== "\\right") throw new Error("open fence");
      return node("mrow", [sign(opens, { stretchy: "true" }), ...inside, sign(fence(), { stretchy: "true" })]);
    }
    if (/^(big|Big|bigg|Bigg)[lrm]?$/.test(name)) return sign(fence());
    if (name === "begin") {
      const kind = words().replace("*", "");
      if (!FENCES[kind] && !/^(matrix|smallmatrix|array|aligned|align|gathered|split|equation|gather)$/.test(kind)) throw new Error(kind);
      if (kind === "array") words();
      const ends = () => tokens[at] === "\\end";
      const rows = cells(ends);
      if (!ends()) throw new Error("open environment");
      at += 1;
      words();
      const grid = node("mtable", rows, /^(align|split)/.test(kind) ? { class: "is-aligned" } : kind === "cases" ? { class: "is-cases" } : undefined);
      const [opens, closes] = FENCES[kind] ?? ["", ""];
      return opens ? node("mrow", [sign(opens, { stretchy: "true" }), grid, ...(closes ? [sign(closes, { stretchy: "true" })] : [])]) : grid;
    }
    if (/^(displaystyle|textstyle|limits|nolimits|nonumber|notag)$/.test(name)) return node("mrow", []);
    if (/^[{}%$#&_|]$/.test(name)) return sign(name === "|" ? "‖" : name);
    throw new Error(name);
  };
  function list(isEnd: () => boolean): MathNode[] {
    const all: MathNode[] = [];
    for (;;) {
      skip();
      if (at >= tokens.length || isEnd()) return all;
      if (tokens[at] === "}" || tokens[at] === "&") throw new Error("unexpected");
      let base = tokens[at] === "_" || tokens[at] === "^" ? node("mrow", []) : atom()!;
      let below: MathNode | null = null, above: MathNode | null = null;
      for (skip(); tokens[at] === "_" || tokens[at] === "^"; skip()) {
        const isBelow = tokens[at++] === "_";
        if (isBelow) below = one();
        else above = one();
      }
      const isStacked = (base.attributes?.movablelimits === "true") || /^(lim|max|min|sup|inf|limsup|liminf)$/.test(String(base.children[0]));
      if (below && above) base = node(isStacked ? "munderover" : "msubsup", [base, below, above]);
      else if (below) base = node(isStacked ? "munder" : "msub", [base, below]);
      else if (above) base = node(isStacked ? "mover" : "msup", [base, above]);
      all.push(base);
    }
  }
  const all = list(() => false);
  if (at < tokens.length) throw new Error("rest");
  return node("mrow", all);
}
