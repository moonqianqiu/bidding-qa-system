// English 文案聚合（Chat 文件同时承载 console；键集合由 Dict 静态校验）。
import type { Dict } from "../zh";
import { enChat } from "./chat";
import { enDashboard } from "./dashboard";
import { enGraph } from "./graph";
import { enEvaluation } from "./evaluation";
import { enAdvanced } from "./advanced";
import { enIngest } from "./ingest";

export const en: Dict = {
  ...enChat,
  ...enDashboard,
  ...enGraph,
  ...enEvaluation,
  ...enAdvanced,
  ...enIngest,
};
