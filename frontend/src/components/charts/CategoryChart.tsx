import {
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { type Summary, vnd } from "../../lib/living";

const colors = [
  "#1d796b",
  "#e38a58",
  "#4776b5",
  "#9578ad",
  "#cead45",
  "#638453",
];

export default function CategoryChart({
  categories,
}: {
  categories: Summary["categories"];
}) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <PieChart>
        <Pie
          data={categories}
          dataKey="amount"
          nameKey="category"
          innerRadius={47}
          outerRadius={78}
        >
          {categories.map((row, i) => (
            <Cell key={row.category} fill={colors[i % colors.length]} />
          ))}
        </Pie>
        <Tooltip formatter={(value) => vnd(Number(value))} />
        <Legend />
      </PieChart>
    </ResponsiveContainer>
  );
}
