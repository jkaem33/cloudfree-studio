import './styles/tokens.css'
import './styles/app.css'
import './styles/controls.css'
import './styles/glass.css'
import './styles/colors.css'
import { hydrate } from './lib/persist'
import { applyTheme } from './lib/theme'

applyTheme()
// The app reads its saved content (language included) while its modules load: they come after it
void hydrate().then(async () => (await import('./Root')).start())
