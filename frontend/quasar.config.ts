// Configuration for your app
// https://v2.quasar.dev/quasar-cli-vite/quasar-config-file

import { defineConfig } from '#q-app';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

export default defineConfig((ctx) => {
  return {
    // https://v2.quasar.dev/quasar-cli-vite/prefetch-feature
    // Quasar evaluates useMeta once at setup on the server: a page whose
    // title comes from loaded data loads it in a `preFetch` hook first (lot BR).
    preFetch: true,

    // app boot file (/src/boot)
    // --> boot files are part of "main.js"
    // https://v2.quasar.dev/quasar-cli-vite/boot-files
    boot: ['design', 'i18n', 'auth', 'sentry', 'shopConfig'],

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#css
    css: ['app.scss'],

    // https://github.com/quasarframework/quasar/tree/dev/extras
    // Polices (Geist) et icônes (Phosphor) sont chargées par src/boot/design.ts.
    extras: [],

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#build
    build: {
      target: {
        browser: 'baseline-widely-available',
        node: 'node22',
      },

      typescript: {
        strict: true,
        vueShim: true,
        extendTsConfig(tsConfig) {
          tsConfig.compilerOptions ??= {};
          tsConfig.compilerOptions.paths ??= {};
          Object.assign(tsConfig.compilerOptions.paths, {
            '@app/api-client': ['../../shared/api-client/src/index.ts'],
            '@app/api-types': ['../../shared/api-types/src/index.ts'],
            '@app/utils': ['../../shared/utils/src/index.ts'],
            '@app/ui/*': ['../../shared/ui/src/*'],
          });
        },
      },

      vueRouterMode: 'history', // SSR requires history mode
      // vueRouterBase,
      // vueDevtools,
      // vueOptionsAPI: false,

      // rebuildCache: true, // rebuilds Vite/linter/etc cache on startup

      // publicPath: '/',

      // app-vite 3 n'expose au code client que les variables préfixées QCLI_ par
      // défaut ; on conserve le préfixe VITE_ (VITE_API_URL…) attendu par les
      // Dockerfiles, docker-compose et la CI.
      env: {
        clientPrefix: 'VITE_',
      },
      // define: {},
      // ignorePublicFolder: true,
      // minify: false,
      // distDir

      extendViteConf(viteConf) {
        viteConf.resolve = viteConf.resolve ?? {};
        viteConf.resolve.alias = {
          ...((viteConf.resolve.alias as Record<string, string> | undefined) ?? {}),
          '@app/api-client': path.resolve(__dirname, '../shared/api-client/src/index.ts'),
          '@app/api-types': path.resolve(__dirname, '../shared/api-types/src/index.ts'),
          '@app/utils': path.resolve(__dirname, '../shared/utils/src/index.ts'),
          '@app/ui': path.resolve(__dirname, '../shared/ui/src'),
        };
        // Les composants de shared/ui importent vue et quasar (code compilé des
        // SFC) : ils doivent se résoudre depuis l'app, pas depuis shared/.
        viteConf.resolve.dedupe = [...(viteConf.resolve.dedupe ?? []), 'vue', 'quasar'];
        // Allow Vite to serve pnpm hoisted packages outside the frontend root
        viteConf.server = viteConf.server ?? {};
        viteConf.server.fs = viteConf.server.fs ?? {};
        viteConf.server.fs.allow = [
          ...(viteConf.server.fs.allow ?? []),
          path.resolve(__dirname, '..'),
        ];
        // Bundle workspace packages into SSR build (avoids workspace:* refs in dist/ssr/package.json)
        viteConf.ssr = viteConf.ssr ?? {};
        const existingNoExternal = viteConf.ssr.noExternal;
        const noExternalList = Array.isArray(existingNoExternal) ? existingNoExternal : [];
        viteConf.ssr.noExternal = [
          ...noExternalList,
          '@app/api-client',
          '@app/api-types',
          '@app/utils',
          '@app/ui',
        ];
      },
      // viteVuePluginOptions: {},

      vitePlugins: [
        [
          '@intlify/unplugin-vue-i18n/vite',
          {
            // if you want to use Vue I18n Legacy API, you need to set `compositionOnly: false`
            // compositionOnly: false,

            // if you want to use named tokens in your Vue I18n messages, such as 'Hello {name}',
            // you need to set `runtimeOnly: false`
            // runtimeOnly: false,

            ssr: ctx.modeName === 'ssr',

            // you need to set i18n resource including paths !
            include: [fileURLToPath(new URL('./src/i18n', import.meta.url))],
          },
        ],
        [
          'vite-plugin-checker',
          {
            vueTsc: true,
            eslint: {
              lintCommand: 'eslint -c ./eslint.config.js "./src/**/*.{ts,js,mjs,cjs,vue}"',
              useFlatConfig: true,
            },
          },
          { server: false },
        ],
      ],
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#devserver
    devServer: {
      // https: true,
      open: true, // opens browser window automatically
    },

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#framework
    framework: {
      config: {},

      // iconSet: 'material-icons', // Quasar icon set
      // lang: 'en-US', // Quasar language pack

      // For special cases outside of where the auto-import strategy can have an impact
      // (like functional components as one of the examples),
      // you can manually specify Quasar components/directives to be available everywhere:
      //
      // components: [],
      // directives: [],

      // Quasar plugins
      plugins: ['Meta', 'Cookies'],
    },

    // animations: 'all', // --- includes all animations
    // https://v2.quasar.dev/options/animations
    animations: [],

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#sourcefiles
    // sourceFiles: {
    //   rootComponent: 'src/App.vue',
    //   router: 'src/router/index',
    //   store: 'src/store/index',
    //   pwaRegisterServiceWorker: 'src-pwa/register-service-worker',
    //   pwaServiceWorker: 'src-pwa/custom-service-worker',
    //   pwaManifestFile: 'src-pwa/manifest.json',
    //   electronMain: 'src-electron/electron-main',
    //   electronPreload: 'src-electron/electron-preload'
    //   bexManifestFile: 'src-bex/manifest.json
    // },

    // https://v2.quasar.dev/quasar-cli-vite/developing-ssr/configuring-ssr
    ssr: {
      prodPort: 3000, // The default port that the production server should use
      // (gets superseded if process.env.PORT is specified at runtime)

      middlewares: [
        'seo', // robots.txt and sitemap.xml (R8 / U6)
        'siteIcon', // /favicon.ico and the chosen icon on this origin
        'render', // keep this as last one
      ],

      // Les paquets du workspace (@app/*) sont bundlés dans le JS SSR via
      // ssr.noExternal ; app-vite 3 les épinglerait pourtant dans le
      // package.json généré, et `npm install` dans l'image de production
      // échouerait à les résoudre. On les retire.
      extendSSRPackageJson(pkgJson) {
        for (const name of Object.keys(pkgJson.dependencies ?? {})) {
          if (name.startsWith('@app/')) delete pkgJson.dependencies[name];
        }
      },
      // extendSSRWebserverConf (esbuildConf) {},

      // manualStoreSerialization: true,
      // manualStoreSsrContextInjection: true,
      // manualStoreHydration: true,
      // manualPostHydrationTrigger: true,

      pwa: false,
      // pwaOfflineHtmlFilename: 'offline.html', // do NOT use index.html as name!

      // pwaExtendGenerateSWOptions (cfg) {},
      // pwaExtendInjectManifestOptions (cfg) {}
    },

    // https://v2.quasar.dev/quasar-cli-vite/developing-pwa/configuring-pwa
    pwa: {
      workboxMode: 'GenerateSW', // 'GenerateSW' or 'InjectManifest'
      // swFilename: 'sw.js',
      // manifestFilename: 'manifest.json',
      // extendManifestJson (json) {},
      // useCredentialsForManifestTag: true,
      // injectPwaMetaTags: false,
      // extendPWACustomSWConf (esbuildConf) {},
      // extendGenerateSWOptions (cfg) {},
      // extendInjectManifestOptions (cfg) {}
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-cordova-apps/configuring-cordova
    cordova: {
      // noIosLegacyBuildFlag: true, // uncomment only if you know what you are doing
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-capacitor-apps/configuring-capacitor
    capacitor: {
      hideSplashscreen: true,
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-electron-apps/configuring-electron
    electron: {
      // extendElectronMainConf (esbuildConf) {},
      // extendElectronPreloadConf (esbuildConf) {},

      // extendPackageJson (json) {},

      // Electron preload scripts (if any) from /src-electron, WITHOUT file extension
      preloadScripts: ['electron-preload'],

      // specify the debugging port to use for the Electron app when running in development mode
      inspectPort: 5858,

      bundler: 'packager', // 'packager' or 'builder'

      packager: {
        // https://github.com/electron-userland/electron-packager/blob/master/docs/api.md#options
        // OS X / Mac App Store
        // appBundleId: '',
        // appCategoryType: '',
        // osxSign: '',
        // protocol: 'myapp://path',
        // Windows only
        // win32metadata: { ... }
      },

      builder: {
        // https://www.electron.build/configuration

        appId: 'frontend',
      },
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-browser-extensions/configuring-bex
    bex: {
      // extendBexScriptsConf (esbuildConf) {},
      // extendBexManifestJson (json) {},

      /**
       * The list of extra scripts (js/ts) not in your bex manifest that you want to
       * compile and use in your browser extension. Maybe dynamic use them?
       *
       * Each entry in the list should be a relative filename to /src-bex/
       *
       * @example [ 'my-script.ts', 'sub-folder/my-other-script.js' ]
       */
      extraScripts: [],
    },
  };
});
