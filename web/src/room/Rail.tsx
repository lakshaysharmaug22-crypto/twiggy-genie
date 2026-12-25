import { CaretDown } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";
import type { Step, Usage } from "../chat";

/** Every tool call of one answer, as tickets on a kitchen rail. Open a ticket to see exactly what was sent. */
export default function Rail({ steps, usage, open }: { steps: Step[]; usage?: Usage; open: boolean }) {
  const [shown, setShown] = useState(open);
  useEffect(() => setShown(open), [open]);
  const refused = steps.filter((step) => step.status === "refused").length;

  return (
    <div className="trace" role="group" aria-label="What Genie did">
      <button className="trace-line" aria-expanded={shown} onClick={() => setShown(!shown)}>
        <CaretDown size={14} weight="bold" className={shown ? "" : "turned"} />
        {steps.length} tool {steps.length === 1 ? "call" : "calls"}
        {usage && ` in ${(usage.ms / 1000).toFixed(1)} s`}
        {usage && `, ${whoAnswered(usage)}`}
        {refused > 0 && <em>{refused} refused by the rules</em>}
      </button>
      {shown && (
        <ol className="tickets">
          {steps.map((step) => (
            <motion.li
              key={step.id}
              className={`ticket ${step.status}`}
              initial={{ y: -14, rotate: -5, opacity: 0 }}
              animate={{ y: 0, rotate: 0, opacity: 1 }}
              transition={{ type: "spring", stiffness: 260, damping: 14 }}
            >
              <details>
                <summary>
                  <span className="ticket-label">{step.label}</span>
                  {step.result && <span className="ticket-result">{step.result}</span>}
                </summary>
                <code>
                  {step.tool}({JSON.stringify(step.arguments)}){step.ms !== undefined && ` took ${step.ms} ms`}
                </code>
              </details>
            </motion.li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** Many answers need no AI at all. That is different from an AI that was asked and did not answer. */
function whoAnswered({ models, failed, share_used_up }: Usage): string {
  if (models.length) return models.join(" and ");
  if (!failed?.length) return "no AI needed";
  return share_used_up
    ? "by plain rules: your share of the free AI is used up for today"
    : "by plain rules, because the AI was busy";
}
