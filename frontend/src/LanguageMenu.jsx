import React from 'react';
import { Languages } from 'lucide-react';
import { Combo } from './Controls';
import { languages, useI18n } from './I18n';

export function LanguageMenu() {
  const { t, language, preference, choose } = useI18n();
  const current = languages.find((item) => item.code === language);
  return (
    <div className="language-switch">
      <Combo
        compact
        icon={Languages}
        label={t('language.label') + ' · ' + current.label}
        summary={language.toUpperCase()}
        value={preference}
        options={[
          { value: 'auto', label: t('language.auto') },
          ...languages.map(({ code, label, locale }) => ({ value: code, label, lang: locale })),
        ]}
        onChange={choose}
      />
    </div>
  );
}
