import { useState } from "react";
import { useTranslation } from "react-i18next";

const ZOOMS = [100, 150, 200, 300];

interface PageImageProps {
  src: string;
  alt: string;
  /** The name of the scroll region, if the screen has a part with the usual name. */
  boxLabel?: string;
  /** The size of the image in pixels, after it loads. */
  onSize: (width: number, height: number) => void;
}

/** The image of a page with zoom. A large image scrolls in its own box. */
export function PageImage({ src, alt, boxLabel, onSize }: PageImageProps) {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [failed, setFailed] = useState(false);
  const zoom = ZOOMS[step];

  if (failed) return <p className="staff-error">{t("staff.pageText.noImage")}</p>;
  return (
    <div className="staff-image">
      <div className="staff-actions">
        <button
          type="button"
          className="button-secondary"
          disabled={step === 0}
          onClick={() => setStep(step - 1)}
        >
          {t("staff.pageText.zoomOut")}
        </button>
        <span className="staff-number">{zoom}%</span>
        <button
          type="button"
          className="button-secondary"
          disabled={step === ZOOMS.length - 1}
          onClick={() => setStep(step + 1)}
        >
          {t("staff.pageText.zoomIn")}
        </button>
      </div>
      <div
        className="staff-image-box"
        role="region"
        aria-label={boxLabel ?? t("staff.pageText.imageBox")}
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll this region with the arrow keys.
        tabIndex={0}
      >
        <img
          src={src}
          alt={alt}
          style={{ width: `${zoom}%` }}
          onLoad={(event) =>
            onSize(event.currentTarget.naturalWidth, event.currentTarget.naturalHeight)
          }
          onError={() => setFailed(true)}
        />
      </div>
    </div>
  );
}
