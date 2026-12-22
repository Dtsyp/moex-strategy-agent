import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            if (id.includes('/@ant-design/icons')) return 'icons'
            if (id.includes('/antd/')) return 'antd'
            if (/\/(react-dom|react|scheduler)\//.test(id)) return 'react'
            if (/\/(axios|@tanstack|dayjs)\//.test(id)) return 'requests'
            return 'vendor'
          }
          if (id.includes('commonjsHelpers')) return 'react'
        },
      },
    },
  },
})
