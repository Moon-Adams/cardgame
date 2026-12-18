'use strict';

const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const UNKNOWN = '未声明';
const extensions = new Map([
  ['.js', ts.ScriptKind.JS], ['.mjs', ts.ScriptKind.JS], ['.cjs', ts.ScriptKind.JS],
  ['.jsx', ts.ScriptKind.JSX], ['.ts', ts.ScriptKind.TS], ['.mts', ts.ScriptKind.TS],
  ['.cts', ts.ScriptKind.TS], ['.tsx', ts.ScriptKind.TSX],
]);

// Skip quoted attributes, comments and raw-text elements while locating script bodies.
function inlineScripts(html, filename) {
  const sources = [];
  const tags = /<!--|<([a-z][\w:-]*)\b/ig;
  const end = /(?:[^>"']|"[^"]*"|'[^']*')*>/y;
  let match;
  while ((match = tags.exec(html))) {
    if (!match[1]) {
      const offset = html.indexOf('-->', tags.lastIndex);
      tags.lastIndex = offset < 0 ? html.length : offset + 3;
      continue;
    }
    const tag = match[1].toLowerCase();
    end.lastIndex = tags.lastIndex;
    const attributes = end.exec(html);
    if (!attributes) throw Error(filename + ' 有未结束的 HTML 开始标签');
    tags.lastIndex = end.lastIndex;
    if (!['script', 'style', 'textarea', 'title', 'xmp', 'iframe', 'noembed', 'noframes'].includes(tag)) continue;
    const close = new RegExp('</' + tag + '\\s*>', 'ig');
    close.lastIndex = end.lastIndex;
    const closing = close.exec(html);
    if (!closing) throw Error(filename + ' 有未结束的 ' + tag + ' 元素');
    tags.lastIndex = close.lastIndex;
    if (tag !== 'script') continue;

    const attrs = Object.create(null);
    for (const item of attributes[0].matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
      attrs[item[1].toLowerCase()] ??= item[2] ?? item[3] ?? item[4] ?? '';
    }
    if ('src' in attrs) continue;
    const type = (attrs.type || '').trim().toLowerCase().split(';')[0];
    let kind = ts.ScriptKind.JS;
    if (/^(?:text|application)\/(?:typescript|x-typescript)$/.test(type)) kind = ts.ScriptKind.TS;
    else if (type === 'text/jsx' || type === 'text/babel') kind = ts.ScriptKind.JSX;
    else if (type === 'text/tsx') kind = ts.ScriptKind.TSX;
    else if (type && type !== 'module' && !/^(?:(?:text|application)\/(?:x-)?(?:java|ecma)script(?:1\.[0-5])?|text\/(?:jscript|livescript))$/.test(type)) continue;
    sources.push({source: html.slice(end.lastIndex, closing.index), kind, offset: end.lastIndex});
  }
  return sources;
}

function compact(node, limit = 78) {
  const value = node.getText().replace(/\s+/g, ' ').trim();
  return value.length <= limit ? value : value.slice(0, limit - 1) + '…';
}

// Restrict inference to expressions whose syntax fixes the resulting primitive type.
function primitive(expr) {
  if (!expr) return UNKNOWN;
  if (ts.isParenthesizedExpression(expr)) return primitive(expr.expression);
  if (ts.isStringLiteralLike(expr) || ts.isTemplateExpression(expr) || ts.isTypeOfExpression(expr)) return 'string';
  if (ts.isNumericLiteral(expr)) return 'number';
  if (ts.isBigIntLiteral(expr)) return 'bigint';
  if (expr.kind === ts.SyntaxKind.NullKeyword) return 'null';
  if (ts.isVoidExpression(expr)) return 'undefined';
  if ([ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword].includes(expr.kind)) return 'boolean';
  if (ts.isPrefixUnaryExpression(expr) && expr.operator === ts.SyntaxKind.ExclamationToken) return 'boolean';
  if (ts.isBinaryExpression(expr) && /^(===?|!==?|>=?|<=?|in|instanceof)$/.test(expr.operatorToken.getText())) return 'boolean';
  return UNKNOWN;
}

function parameterText(param) {
  const type = param.type || ts.getJSDocType(param);
  const tokens = [param.dotDotDotToken ? '...' : '', param.name.getText(), param.questionToken ? '?' : '',
    ': ', type ? type.getText() : primitive(param.initializer)];
  if (param.initializer) tokens.push(' = ', param.initializer.getText());
  return tokens.join('').replace(/\s+/g, ' ');
}

function boundName(node) {
  const p = node.parent;
  if (!p) return '';
  if (p.initializer === node && p.name) return compact(p.name);
  if (ts.isBinaryExpression(p) && p.right === node && p.operatorToken.kind === ts.SyntaxKind.EqualsToken) return compact(p.left);
  if (ts.isTypeAliasDeclaration(p) || ts.isPropertySignature(p) || ts.isParameter(p)) return compact(p.name);
  if (ts.isParenthesizedExpression(p) || ts.isAsExpression(p) || ts.isSatisfiesExpression(p)) return boundName(p);
  return '';
}

function localName(node, at) {
  if (ts.isConstructorDeclaration(node)) return 'constructor';
  if (ts.isGetAccessorDeclaration(node)) return 'get ' + compact(node.name);
  if (ts.isSetAccessorDeclaration(node)) return 'set ' + compact(node.name);
  if (node.name) return compact(node.name);
  const bound = boundName(node);
  if (bound) return bound;
  if (ts.isCallSignatureDeclaration(node)) return '调用签名@' + at;
  if (ts.isConstructSignatureDeclaration(node) || ts.isConstructorTypeNode(node)) return '构造签名@' + at;
  const parent = node.parent;
  if (ts.isCallExpression(parent) && parent.arguments.includes(node)) {
    const discriminator = parent.arguments[0];
    const label = ts.isStringLiteralLike(discriminator) ? '(' + compact(discriminator, 36) + ')' : '';
    return compact(parent.expression, 48) + label + ' 参数' + (parent.arguments.indexOf(node) + 1) + '@' + at;
  }
  return '匿名函数@' + at;
}

// A binding pattern maps keys to local names, e.g. { source: local } declares local.
function collectBindings(pattern, names) {
  if (ts.isIdentifier(pattern)) names.add(pattern.text);
  else for (const element of pattern.elements) {
    if (ts.isBindingElement(element)) collectBindings(element.name, names);
  }
}

function collectReturnedNames(expr, names) {
  if (!expr) return;
  if (ts.isParenthesizedExpression(expr) || ts.isAsExpression(expr) || ts.isTypeAssertionExpression(expr) ||
      ts.isSatisfiesExpression(expr) || ts.isNonNullExpression(expr)) {
    collectReturnedNames(expr.expression, names);
  } else if (ts.isConditionalExpression(expr)) {
    collectReturnedNames(expr.whenTrue, names);
    collectReturnedNames(expr.whenFalse, names);
  } else if (ts.isIdentifier(expr)) {
    names.add(expr.text);
  } else if (ts.isPropertyAccessExpression(expr)) {
    names.add(expr.name.getText());
  } else if (ts.isElementAccessExpression(expr)) {
    const key = expr.argumentExpression;
    if (ts.isStringLiteralLike(key) || ts.isNumericLiteral(key)) names.add(key.text);
  } else if (ts.isObjectLiteralExpression(expr)) {
    for (const property of expr.properties) {
      const key = property.name;
      if (!key) continue;
      if (ts.isIdentifier(key) || ts.isStringLiteralLike(key) || ts.isNumericLiteral(key)) names.add(key.text);
      else if (ts.isComputedPropertyName(key) &&
               (ts.isStringLiteralLike(key.expression) || ts.isNumericLiteral(key.expression))) {
        names.add(key.expression.text);
      }
    }
  }
}

// Inspect only the body's own statements. Nested functions get separate rows.
function bodyFacts(body) {
  const calls = new Set(), writes = new Set(), returns = [], throws = [];
  const variables = new Set(), returnedNames = new Set();
  function visit(node) {
    if (ts.isFunctionLike(node) || ts.isClassLike(node) || ts.isModuleDeclaration(node)) return;
    if (ts.isVariableDeclaration(node)) collectBindings(node.name, variables);
    if (ts.isCallExpression(node) && calls.size < 3) calls.add(compact(node.expression, 52));
    if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment &&
        node.operatorToken.kind <= ts.SyntaxKind.LastAssignment && writes.size < 3) writes.add(compact(node.left, 52));
    if (ts.isReturnStatement(node)) returns.push(node.expression);
    if (ts.isThrowStatement(node)) throws.push(node.expression);
    ts.forEachChild(node, visit);
  }
  if (body) {
    visit(body);
    if (!ts.isBlock(body)) returns.push(body);
  }
  for (const expr of returns) collectReturnedNames(expr, returnedNames);
  return {calls: [...calls], writes: [...writes], variables, returnedNames, returns, throws};
}

function purpose(node, facts) {
  const docs = ts.getJSDocCommentsAndTags(node).filter(ts.isJSDoc);
  for (const doc of docs) {
    const comment = ts.getTextOfJSDocComment(doc.comment)?.trim();
    if (comment) return comment.replace(/\s+/g, ' ');
  }
  // A variable statement commonly owns the comment documenting its arrow initializer.
  let owner = node;
  if (ts.isVariableDeclaration(node.parent)) owner = node.parent.parent.parent;
  const file = node.getSourceFile();
  const ranges = ts.getLeadingCommentRanges(file.text, owner.pos) || [];
  const last = ranges.at(-1);
  if (last && last.kind === ts.SyntaxKind.SingleLineCommentTrivia &&
      /^[^\S\n]*\n[^\S\n]*$/.test(file.text.slice(last.end, owner.getStart(file)))) {
    const comment = file.text.slice(last.pos + 2, last.end).trim();
    if (/[\p{L}]{2,}/u.test(comment) && !/^[@/]|eslint|ts-ignore|ts-expect-error/.test(comment)) {
      return comment;
    }
  }
  if (!node.body) return '声明调用参数与返回约定。';
  const effects = [];
  if (facts.calls.length) effects.push('调用 ' + facts.calls.join('、'));
  if (facts.writes.length) effects.push('更新 ' + facts.writes.join('、'));
  const values = facts.returns.filter(Boolean);
  if (values.length) effects.push('返回表达式包括 ' + compact(values[0]));
  if (facts.throws.length) effects.push('含抛出 ' + compact(facts.throws[0]));
  if (!effects.length && node.body.statements?.length) effects.push('执行 ' + compact(node.body.statements[0]));
  return effects.length ? effects.join('，') + '。' : '函数体为空。';
}

function resultType(node, facts) {
  const declared = node.type || ts.getJSDocReturnType(node);
  if (declared) return declared.getText().replace(/\s+/g, ' ');
  if (ts.isConstructorDeclaration(node)) return '构造实例';
  if (!node.body || node.asteriskToken) return UNKNOWN;
  let type;
  if (!facts.returns.some(Boolean)) type = 'void';
  else {
    const tail = ts.isBlock(node.body) ? node.body.statements.at(-1) : node.body;
    if (!tail || (ts.isBlock(node.body) && !ts.isReturnStatement(tail))) return UNKNOWN;
    const types = new Set(facts.returns.map(expr => expr ? primitive(expr) : 'undefined'));
    if (types.has(UNKNOWN)) return UNKNOWN;
    type = [...types].join(' | ');
  }
  return node.modifiers?.some(m => m.kind === ts.SyntaxKind.AsyncKeyword) ? 'Promise<' + type + '>' : type;
}

function extract(filename, text) {
  const ext = path.extname(filename).toLowerCase();
  const sources = ext === '.html' || ext === '.htm' ? inlineScripts(text, filename) :
    [{source: text, kind: extensions.get(ext), offset: 0}];
  const rows = [];
  const lines = ts.computeLineStarts(text);
  for (const {source, kind, offset} of sources) {
    if (!kind) throw Error('不支持的文件类型 ' + filename);
    const ast = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true, kind);
    function location(pos) {
      return ts.computeLineAndCharacterOfPosition(lines, pos + offset);
    }
    for (const diagnostic of ast.parseDiagnostics) {
      const loc = location(diagnostic.start ?? 0);
      throw Error(filename + ':' + (loc.line + 1) + ':' + (loc.character + 1) + ' ' +
        ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n'));
    }
    function walk(node, scope) {
      let inner = scope;
      if (ts.isFunctionLike(node)) {
        const {line, character} = location(node.getStart(ast));
        const name = localName(node, (line + 1) + ':' + (character + 1));
        inner = [...scope, name];
        const facts = bodyFacts(node.body);
        rows.push({
          name: inner.join('.') + (node.body ? '' : '〔声明〕'), line: line + 1,
          inputs: node.parameters.map(parameterText).join(', ') || '无',
          variables: [...facts.variables].join(', '), returns: [...facts.returnedNames].join(', '),
          output: resultType(node, facts), purpose: purpose(node, facts),
        });
      } else if (ts.isClassLike(node) || ts.isInterfaceDeclaration(node) || ts.isModuleDeclaration(node) ||
                 ts.isObjectLiteralExpression(node) || ts.isTypeLiteralNode(node)) {
        const owner = node.name ? compact(node.name) : boundName(node);
        if (owner) inner = [...scope, owner];
      }
      ts.forEachChild(node, child => walk(child, inner));
    }
    walk(ast, []);
  }
  return rows;
}

function main() {
  const utf8 = new TextDecoder('utf-8', {fatal: true});
  const paths = JSON.parse(utf8.decode(fs.readFileSync(0)));
  if (!Array.isArray(paths) || paths.some(p => typeof p !== 'string')) throw Error('输入应为 JSON 路径数组');
  const catalog = Object.create(null);
  for (const file of paths) {
    try {
      catalog[file] = extract(file, utf8.decode(fs.readFileSync(file)));
    } catch (error) {
      throw Error(file + '：' + error.message);
    }
  }
  process.stdout.write(JSON.stringify(catalog));
}

if (require.main === module) {
  try {
    main();
  } catch (error) {
    process.stderr.write(error.message + '\n');
    process.exitCode = 1;
  }
}
module.exports = {extract};

