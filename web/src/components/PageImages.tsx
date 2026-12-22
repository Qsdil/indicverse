import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import "./PageImages.css";

interface PageProps {
  url: string;
  number: number;
  reference: string;
}

function PageImage({ url, number, reference }: PageProps) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  // The box has its size before the image loads, so the page does not move.
  return (
    <div className="page-image">
      {failed ? (
        <p role="alert">{t("page.failed", { number })}</p>
      ) : (
        <img
          src={url}
          alt={t("page.alt", { ref: reference, number })}
          onError={() => setFailed(true)}
        />
      )}
    </div>
  );
}

interface PageImagesProps {
  /** The URLs of the page images, in the order of the text. It is not empty. */
  urls: string[];
  /** The page number of each URL. */
  numbers: number[];
  reference: string;
}

/** A link that opens the page images below the result. A closed link loads no image. */
export function PageImages({ urls, numbers, reference }: PageImagesProps) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        className="page-link"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      >
        {t("page.show")}
      </button>
      <div id={id} className="page-images" hidden={!open}>
        {open
          ? urls.map((url, index) => (
              <PageImage key={url} url={url} number={numbers[index]} reference={reference} />
            ))
          : null}
      </div>
    </div>
  );
}
