// Naming: an e-mail is an "Email"; "Template" is used only for master templates.
export const isMasterDoctype = (templateDoctype?: string) => templateDoctype === 'Email Template Master'

/** Capitalised label, e.g. for the builder header: "Email" or "Master template". */
export const documentLabel = (templateDoctype?: string) => (isMasterDoctype(templateDoctype) ? 'Master template' : 'Email')

/** Lower-case noun for sentences: "email" or "template". */
export const documentNoun = (templateDoctype?: string) => (isMasterDoctype(templateDoctype) ? 'template' : 'email')
