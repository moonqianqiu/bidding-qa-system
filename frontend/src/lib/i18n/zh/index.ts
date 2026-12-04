// 中文文案聚合（zh 为类型唯一来源；新增文案先加到对应 feature 文件）。
import { zhChat } from "./chat";
import { zhConsole } from "./console";
import { zhDashboard } from "./dashboard";
import { zhGraph } from "./graph";
import { zhEvaluation } from "./evaluation";
import { zhAdvanced } from "./advanced";
import { zhIngest } from "./ingest";

export const zh = {
  ...zhChat,
  ...zhConsole,
  ...zhDashboard,
  ...zhGraph,
  ...zhEvaluation,
  ...zhAdvanced,
  ...zhIngest,
};

export type Dict = typeof zh;
