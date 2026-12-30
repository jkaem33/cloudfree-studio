/** Chat: previous answers, prompt library, folder choice, limits, what the Enterprise mode switches off. */
export const chatMore = {
  versions: {
    count: { one: '{count} previous answer', other: '{count} previous answers' },
    nth: 'Previous answer {n}',
    use: 'Use this answer',
    usedOnly: 'This answer is back in the chat.',
    used: 'This answer is back in the chat. The other one is now under “Previous answers”.',
    copy: 'Copy this answer',
    failed: 'The answer could not be brought back: {error}',
  },
  interruptedEdit: {
    title: 'The answer to your changed question broke off. The earlier messages are back in the chat.',
    question: 'Changed question',
    answer: 'Start of the new answer',
    use: 'Use this question',
    discard: 'Discard',
    failed: 'That could not be discarded: {error}',
  },
  send: {
    tooLong: 'Your message has {length} characters. At most {limit} fit into one message. Shorten it or split it into several messages.',
  },
  editGone: 'Another window changed this chat, and the question you were changing is no longer there. Your text is in the message field now.',
  deletedElsewhere: 'This chat was deleted in another window. Nothing more can be sent here. Copy what you still need, or start a new chat.',
  announce: {
    stopped: 'Answer stopped',
  },
  plus: {
    label: 'Add',
    title: 'Attach a file, prompts and more. In the field, / opens the commands.',
    attachHint: 'PDF, Word, Excel, PowerPoint, text',
    attachHintVision: 'or drop it on the window',
    helperHint: 'idea to image prompt',
  },
  slash: {
    title: 'Commands',
    found: { one: '1 command. Arrow keys choose, Enter runs it.', other: '{count} commands. Arrow keys choose, Enter runs one.' },
    thinkingOn: 'Turn thinking on',
    thinkingOff: 'Turn thinking off',
    newChat: 'New chat',
    saved: 'Saved prompt',
  },
  prompts: {
    remove: 'Remove prompt: {text}',
    removed: 'Prompt removed.',
    empty: 'No saved prompts yet. Write something in the message field and save it here.',
    full: 'The prompt could not be saved: the storage of this window is full. Remove prompts you no longer need.',
  },
  folders: {
    gone: {
      one: '1 chosen folder is no longer shared and is not searched. Choose another one, or share it again under Settings › Knowledge.',
      other: '{count} chosen folders are no longer shared and are not searched. Choose others, or share them again under Settings › Knowledge.',
    },
    goneShort: { one: '1 folder missing', other: '{count} folders missing' },
    goneItem: 'Folder no longer shared',
    enterprise: 'Folders cannot be shared in the Enterprise mode: Cloudfree Studio reads nothing outside the encrypted drive there.',
    skipped: { one: '1 more file is not searched (limit per folder)', other: '{count} more files are not searched (limit per folder)' },
    otherFormats: { one: '1 file in another format', other: '{count} files in other formats' },
    noAccess: 'No access to this folder or a part of it. What was read before stays searchable. Check the folder permissions.',
  },
  localApi: {
    offline: 'Off in the Offline mode: programs cannot reach it. In the Standard mode it works again as set before.',
    enterprise: 'Not available in the Enterprise mode: programs cannot reach it.',
  },
}
