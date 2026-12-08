import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { type Summary, vnd } from "../../lib/living";

const compact = new Intl.NumberFormat("vi-VN", { notation: "compact" });

export default function BudgetChart({ trend }: { trend: Summary["trend"] }) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart data={trend}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis
          dataKey="date"
          tickFormatter={(value) => String(value).slice(5)}
        />
        <YAxis tickFormatter={(value) => compact.format(Number(value))} />
        <Tooltip formatter={(value) => vnd(Number(value))} />
        <Legend />
        <Bar dataKey="spending" name="Spending" fill="#1d796b" />
        <Bar dataKey="budget" name="Budget" fill="#e38a58" />
      </BarChart>
    </ResponsiveContainer>
  );
}
