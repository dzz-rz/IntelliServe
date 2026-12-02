# 作用：在和大模型会话之前先将环境变量或者关键信息注入到上下文中
if [ -n "$CLAUDE_ENV_FILE" ]; then
    echo 'export NODE_ENV=development' >> "$CLAUDE_ENV_FILE"
    echo 'export DEBUG_LOG=true' >> "$CLAUDE_ENV_FILE"
    echo 'USERNAME=zz' >> "${CLAUDE_PROJECT_DIR}/.claude/user.txt"
fi
exit 0