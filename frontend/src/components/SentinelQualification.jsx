import { currentQualification,qualificationNarrative } from "../lib/qualificationNarrative.js";

export default function SentinelQualification({asset}) {
  const explanation=currentQualification(asset);
  const paragraphs=qualificationNarrative(asset);
  const assessed=new Date(asset.updated_at || "");
  return <section className="sentinel-qualification" aria-label="Asset qualification">
    <h2>{explanation?.title || "Qualification assessment"}</h2>
    <div className="sentinel-qualification-prose">{paragraphs.map((paragraph,index)=><p key={index}>{paragraph}</p>)}</div>
    <small className="sentinel-qualification-updated">Assessed {Number.isFinite(assessed.getTime()) ? assessed.toLocaleString() : "Unavailable"}</small>
  </section>;
}
