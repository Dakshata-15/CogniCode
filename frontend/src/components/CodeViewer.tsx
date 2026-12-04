import { useEffect, useRef } from "react";
import { Highlight, themes } from "prism-react-renderer";
import { useTheme } from "../hooks/useTheme";

interface CodeViewerProps {
  code: string;
  language: string;
  filePath: string;
  highlightLine?: number | null;
}

function mapPrismLanguage(language: string, filePath: string): string {
  const lower = filePath.toLowerCase();
  if (lower.endsWith(".tsx")) return "tsx";
  if (lower.endsWith(".jsx")) return "jsx";
  switch (language) {
    case "python":
      return "python";
    case "java":
      return "java";
    case "typescript":
      return "typescript";
    case "javascript":
      return "javascript";
    case "json":
      return "json";
    case "yaml":
      return "yaml";
    case "markdown":
      return "markdown";
    case "sql":
      return "sql";
    case "xml":
    case "html":
      return "markup";
    case "css":
      return "css";
    case "shell":
      return "bash";
    default:
      return "markup";
  }
}

export function CodeViewer({ code, language, filePath, highlightLine }: CodeViewerProps) {
  const { theme } = useTheme();
  const targetRef = useRef<HTMLDivElement | null>(null);
  const prismLang = mapPrismLanguage(language, filePath);

  useEffect(() => {
    if (highlightLine && targetRef.current) {
      targetRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [highlightLine, filePath]);

  return (
    <Highlight
      theme={theme === "dark" ? themes.vsDark : themes.github}
      code={code}
      language={prismLang}
    >
      {({ className, style, tokens, getLineProps, getTokenProps }) => (
        <pre
          className={`${className} overflow-x-auto text-xs leading-5 p-3 font-mono`}
          style={{ ...style, background: "transparent", margin: 0 }}
        >
          {tokens.map((line, i) => {
            const lineNumber = i + 1;
            const isHighlighted = highlightLine === lineNumber;
            return (
              <div
                key={lineNumber}
                ref={isHighlighted ? targetRef : undefined}
                {...getLineProps({ line })}
                className={`flex px-2 rounded-sm ${
                  isHighlighted
                    ? "bg-accent-violet/20 border-l-2 border-accent-violet"
                    : "hover:bg-surface-2/40"
                }`}
              >
                <span className="w-11 shrink-0 select-none text-right pr-4 text-ink-muted">
                  {lineNumber}
                </span>
                <span className="flex-1 whitespace-pre">
                  {line.map((token, key) => (
                    <span key={key} {...getTokenProps({ token })} />
                  ))}
                </span>
              </div>
            );
          })}
        </pre>
      )}
    </Highlight>
  );
}
