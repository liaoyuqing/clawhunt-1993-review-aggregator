"""预设短语、对象类型与评分字段的单一真源。"""

from __future__ import annotations

OBJECT_COURSE = "course"
OBJECT_SESSION = "session"
OBJECT_INSTRUCTOR = "instructor"

OBJECT_TYPES: tuple[str, ...] = (OBJECT_COURSE, OBJECT_SESSION, OBJECT_INSTRUCTOR)

# 预设短语（客户侧固定词条，评价里的 tag 只能取自这组；计数与排序都按这里的下标）
PRESET_TAGS: tuple[str, ...] = (
    "内容实用",
    "讲师专业",
    "组织有序",
    "互动充分",
    "案例丰富",
    "节奏适中",
    "资料完整",
    "场地舒适",
)

# 评价状态：只有 visible 参与聚合
STATUS_VISIBLE = "visible"
STATUS_HIDDEN = "hidden"
STATUS_REMOVED = "removed"
REVIEW_STATUSES: tuple[str, ...] = (STATUS_VISIBLE, STATUS_HIDDEN, STATUS_REMOVED)

# 汇总字段 -> 评价表评分列 的映射（均分字段顺序固定，diff 日志也按此顺序输出）
RATING_FIELDS: tuple[tuple[str, str], ...] = (
    ("avg_overall", "overall_rating"),
    ("avg_content", "content_rating"),
    ("avg_instructor", "instructor_rating"),
    ("avg_organization", "organization_rating"),
)

AVG_COLUMNS: tuple[str, ...] = tuple(name for name, _ in RATING_FIELDS)
SUMMARY_COMPARABLE_FIELDS: tuple[str, ...] = (
    "visible_count",
    *AVG_COLUMNS,
    "distribution",
    "top_tags",
)
