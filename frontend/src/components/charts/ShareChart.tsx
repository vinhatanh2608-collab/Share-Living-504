import {
  Bar,
  BarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { vnd } from "../../lib/living";

const compact = new Intl.NumberFormat("vi-VN", { notation: "compact" });

export default function ShareChart({
  personal,
  group,
}: {
  personal: number;
  group: number;
}) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart
        layout="vertical"
        data={[
          { name: "Personal", amount: personal },
          { name: "Group share", amount: group },
        ]}
      >
        <XAxis
          type="number"
          tickFormatter={(value) => compact.format(Number(value))}
        />
        <YAxis type="category" dataKey="name" width={90} />
        <Tooltip formatter={(value) => vnd(Number(value))} />
        <Bar dataKey="amount" name="Spending" fill="#1d796b" />
      </BarChart>
    </ResponsiveContainer>
  );
}
