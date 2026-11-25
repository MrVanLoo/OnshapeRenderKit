import { render } from 'preact';
import { App } from './app/App';
import './app/styles.css';

const root = document.getElementById('app');
if (!root) throw new Error('missing #app');
render(<App />, root);
