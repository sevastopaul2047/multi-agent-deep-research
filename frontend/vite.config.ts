import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const upstream = { target: 'http://127.0.0.1:8000', changeOrigin: false }
const proxy = { '/api': upstream, '/health': upstream }
export default defineConfig({ plugins: [react()], server: { proxy }, preview: { proxy } })
