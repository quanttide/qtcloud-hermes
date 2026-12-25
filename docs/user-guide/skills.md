# 治理自己的技能库

技能库的成本有两层，别混：**索引成本**（每个技能的 name + description，每次会话都在、参与触发竞争）与**触发成本**（SKILL.md 正文，只在被加载时进上下文）。`qtcloud-hermes skills` 管的是第二层与一致性，去留判定归人。

## 四个命令

```bash
qtcloud-hermes skills audit              # 体量 + 归属 + 使用史，列不符合规范的技能
qtcloud-hermes skills audit --unused     # 只看零使用的（归档候选）
qtcloud-hermes skills audit --all        # 连 profiles/ 与仓内 .agents/skills 一起扫
qtcloud-hermes skills refs               # 整洁度：孤儿 references、吊指针、无一级标题、空壳、疑似断章
qtcloud-hermes skills drift              # 同一判据一处：同题词在几个技能里各有一份
qtcloud-hermes skills drift --no-refs    # 只扫 SKILL.md（快，先看主干重复）
qtcloud-hermes skills verify-split <改后目录> <改前备份> [--extra-pool <目录>]  # 拆分验收
```

全部支持 `--json`（稳定契约，供智能体解析）。**退出码：0 无问题 / 1 有问题 / 2 环境错**——可以直接挂钩子。

## 怎么读结果

- `audit` 报的是**违规**：正文超线、超标却没有 `references/`、frontmatter 缺 name/description、description 首句太长。整体行数只作信息项，**不算违规**——把细节搬进 references 后总量必然不减反增，拿它当违规只会逼着人删内容。
- `refs` 报的是**嫌疑不是判决**：断章靠指代词命中，会撞上文件内的习语；吊指针（主干指向不存在的文件）是真问题。
- `drift` 报的是**同题词命中位置**，谁该是正本归人判。
- `verify-split` 两条都要过：**体量过但内容丢 = 白改**。逐行比对会误报标题升级与改写，先 grep 关键词再下结论。

## 口径在哪

阈值、扫描根、同题词全在 `data/rules/skills.toml`——**改口径只改这张表**，代码零改动。加一条新发现的重复（比如某条纪律在三个技能里各写了一份），就往 `[[drift.topic]]` 加一条。
