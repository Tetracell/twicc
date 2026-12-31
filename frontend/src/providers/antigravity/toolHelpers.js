import { BaseToolHelpers } from '../baseHelpers'
import { PROVIDER } from '../../constants'

// Argument names ``agy`` tools use for "what this call works on", best first.
const SUBJECT_ARGS = ['toolSummary', 'CommandLine', 'Path', 'AbsolutePath', 'TargetFile', 'DirectoryPath', 'Query', 'Url']
const PATH_ARGS = ['Path', 'AbsolutePath', 'TargetFile', 'DirectoryPath']

function firstString(input, keys) {
    for (const key of keys) {
        const value = input?.[key]
        if (typeof value === 'string' && value) return value
    }
    return null
}

/**
 * Antigravity tool helpers. Tool names are ``agy``'s own (``run_command``,
 * ``read_file``, ``write_file``, ...); everything not special-cased falls back
 * to the generic JSON view, with a one-line subject taken from the arguments.
 */
export class AntigravityToolHelpers extends BaseToolHelpers {
    static provider = PROVIDER.ANTIGRAVITY

    computeToolSummary(name, input /*, baseDir */) {
        return { displayName: null, inline: firstString(input, SUBJECT_ARGS) }
    }

    getFilePath(name, input) {
        return firstString(input, PATH_ARGS)
    }

    isFileChangeTool(name) {
        return name === 'write_file' || name === 'replace_file_content' || name === 'edit_file'
    }
}

export const antigravityToolHelpers = new AntigravityToolHelpers()
