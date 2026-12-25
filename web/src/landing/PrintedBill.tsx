import { motion } from "motion/react";
import { VegMark } from "../parts/marks";

/** What the example sentence turns into. A bill printer feeds in jerks, so this does too. */
export default function PrintedBill() {
  return (
    <div className="printer" aria-hidden="true">
      <motion.div
        className="bill"
        initial={{ y: "-104%" }}
        animate={{ y: ["-104%", "-74%", "-74%", "-46%", "-46%", "-22%", "-22%", "0%"] }}
        transition={{ duration: 2.4, delay: 0.5, times: [0, 0.14, 0.26, 0.42, 0.54, 0.7, 0.82, 1], ease: "linear" }}
      >
        <h2>Sweet Corner 85</h2>
        <ul className="bill-lines">
          <li>
            <VegMark type="veg" />
            <span className="bill-name">Mysore Masala Dosa</span>
            <span className="bill-count">1</span>
            <span className="bill-price">₹272</span>
          </li>
        </ul>
        <dl className="bill-sums">
          <div className="bill-total">
            <dt>Total</dt>
            <dd>₹272</dd>
          </div>
          <div>
            <dt>Arrives in</dt>
            <dd>20 minutes</dd>
          </div>
          <div>
            <dt>Vegetarian</dt>
            <dd>yes</dd>
          </div>
          <div>
            <dt>Peanut</dt>
            <dd>none</dd>
          </div>
          <div>
            <dt>Under ₹300</dt>
            <dd>yes</dd>
          </div>
        </dl>
        <motion.p
          className="stamp"
          initial={{ scale: 2.4, rotate: -22, opacity: 0 }}
          animate={{ scale: 1, rotate: -8, opacity: 1 }}
          transition={{ type: "spring", stiffness: 420, damping: 22, delay: 3.3 }}
        >
          You said yes
        </motion.p>
      </motion.div>
    </div>
  );
}
