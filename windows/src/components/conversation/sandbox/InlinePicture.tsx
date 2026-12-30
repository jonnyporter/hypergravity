import { useContext, useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api } from "../../../api/client";
import { useApp } from "../../../state/app";
import { HGIconButton } from "../../Icons";
import { Quiet, Sheet } from "../../mac";
import { FileLink } from "../../side/spots";
import { Docs } from "../../side/words";
import { AroundContext } from "../around";
import { AppCard, LoadingPreview, OpenLinkSheet } from "./AppCard";
import { LARGEST_PICTURE, readPicture, wordsIn } from "./pictures";
import { LARGEST_PAGE, drawingPage } from "./policy";
import "../../../styles/sandbox.css";

/** A picture in an answer: out of the folder of the session or out of the text itself. One from the web is only named. */
export function InlinePicture({ source: raw, words, allowsDrawing }: { source: string; words: string; allowsDrawing: boolean }) {
  const { sessionId } = useContext(AroundContext);
  const folder = useApp(({ sessions, details }) => (sessions.find((one) => one.id === sessionId) ?? details[sessionId]?.session)?.workspace_path);
  const [asks, setAsks] = useState(false);
  const source = readPicture(raw, folder);
  let picture: ReactNode;
  if (source.from === "data") picture = <Picture url={source.url} words={words} />;
  else if (source.from === "drawing") picture = allowsDrawing ? <AppCard html={drawingPage(source.svg)} /> : <div className="talk-media-box">{Docs.previewNotShown}</div>;
  else if (source.from === "file") {
    const isLink = !sessionId || (source.isDrawing && !allowsDrawing);
    picture = isLink ? (
      <div className="talk-media-box"><FileLink spot={{ path: source.path }}>{source.path.split("/").pop()}</FileLink></div>
    ) : (
      <FromFolder key={source.path} session={sessionId} path={source.path} isDrawing={source.isDrawing} words={words} />
    );
  } else if (source.from === "web") {
    picture = (
      <div className="talk-media-box">
        <span>Remote image not loaded</span>
        {source.link && <Quiet tone="accent" icon="outside" title={source.link.host} onClick={() => setAsks(true)}>Open image in browser</Quiet>}
        <OpenLinkSheet link={asks ? source.link : null} onClose={() => setAsks(false)} />
      </div>
    );
  } else picture = <span className="talk-sandbox-note">{Docs.couldNotOpenFile}</span>;
  return (
    <figure className="talk-media">
      {picture}
      {words && <figcaption>{words}</figcaption>}
    </figure>
  );
}

function FromFolder({ session, path, isDrawing, words }: { session: string; path: string; isDrawing: boolean; words: string }) {
  const [found, setFound] = useState<{ url?: string; svg?: string } | "none" | null>(null);
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    let isOver = false;
    setFound(null);
    api.getRawFile({ session }, path).then(
      ({ data_base64, mime_type }) => {
        if (isOver) return;
        const size = data_base64.length * 0.75;
        if (!size || size > (isDrawing ? LARGEST_PAGE + 2 : LARGEST_PICTURE)) return setFound("none");
        try {
          setFound(isDrawing ? { svg: wordsIn(data_base64) } : { url: `data:${mime_type};base64,${data_base64}` });
        } catch {
          setFound("none");
        }
      },
      () => !isOver && setFound("none")
    );
    return () => {
      isOver = true;
    };
  }, [session, path, isDrawing, turn]);
  if (!found) return <LoadingPreview />;
  if (found === "none") {
    return (
      <span className="talk-sandbox-note is-bad" role="alert">
        {Docs.couldNotOpenFile}
        <Quiet tone="ink" onClick={() => setTurn(turn + 1)}>{Docs.tryAgain}</Quiet>
      </span>
    );
  }
  return found.svg !== undefined ? <AppCard html={drawingPage(found.svg)} /> : <Picture url={found.url!} words={words} />;
}

function Picture({ url, words }: { url: string; words: string }) {
  const [isOpen, setIsOpen] = useState(false);
  const [isBroken, setIsBroken] = useState(false);
  if (isBroken) return <span className="talk-sandbox-note">{Docs.couldNotOpenFile}</span>;
  return (
    <>
      <button type="button" className="talk-media-picture" aria-label={words ? `Open image: ${words}` : "Open image"} onClick={() => setIsOpen(true)}>
        <img src={url} alt={words || "Image"} draggable={false} onError={() => setIsBroken(true)} />
      </button>
      {isOpen &&
        createPortal(
          <Sheet open onClose={() => setIsOpen(false)} width={Math.min(1100, window.innerWidth - 60)} label="Image">
            <div className="talk-picture">
              <img src={url} alt={words || "Image"} />
              <HGIconButton icon="close" label="Close" onClick={() => setIsOpen(false)} />
            </div>
          </Sheet>,
          document.body
        )}
    </>
  );
}
